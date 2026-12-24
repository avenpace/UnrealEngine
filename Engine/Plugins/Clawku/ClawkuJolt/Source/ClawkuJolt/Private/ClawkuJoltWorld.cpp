#include "ClawkuJoltWorld.h"

#include "HAL/PlatformMisc.h"
#include "Logging/LogMacros.h"

#include <Jolt/Jolt.h>

#include <Jolt/Core/Factory.h>
#include <Jolt/Core/JobSystemThreadPool.h>
#include <Jolt/Core/TempAllocator.h>
#include <Jolt/Physics/Body/BodyCreationSettings.h>
#include <Jolt/Physics/Collision/Shape/BoxShape.h>
#include <Jolt/Physics/Collision/Shape/ConvexHullShape.h>
#include <Jolt/Physics/Collision/Shape/CylinderShape.h>
#include <Jolt/Physics/Collision/Shape/HeightFieldShape.h>
#include <Jolt/Physics/Collision/Shape/MeshShape.h>
#include <Jolt/Physics/Collision/Shape/SphereShape.h>
#include <Jolt/Physics/PhysicsSettings.h>
#include <Jolt/Physics/PhysicsSystem.h>
#include <Jolt/RegisterTypes.h>

#include <cstdarg>

DEFINE_LOG_CATEGORY_STATIC(LogClawkuJolt, Log, All);

// The engine works in centimetres, Z up, left handed; Jolt in metres, Y up, right handed. Swapping Y and Z is the
// whole change of axes, and a triangle keeps the order of its corners: the engine's front face is Jolt's front face.
namespace
{
	inline JPH::Vec3 ToJolt(const FVector& V) { return JPH::Vec3(float(V.X * 0.01), float(V.Z * 0.01), float(V.Y * 0.01)); }
	inline FVector ToEngine(JPH::Vec3Arg V) { return FVector(V.GetX() * 100.0, V.GetZ() * 100.0, V.GetY() * 100.0); }
	inline JPH::Quat ToJolt(const FQuat& Q) { return JPH::Quat(float(-Q.X), float(-Q.Z), float(-Q.Y), float(Q.W)).Normalized(); }
	inline FQuat ToEngine(JPH::QuatArg Q) { return FQuat(-Q.GetX(), -Q.GetZ(), -Q.GetY(), Q.GetW()); }

	namespace Layers
	{
		constexpr JPH::ObjectLayer Still = 0;
		constexpr JPH::ObjectLayer Moving = 1;
	}
	namespace Broad
	{
		constexpr JPH::BroadPhaseLayer Still(0);
		constexpr JPH::BroadPhaseLayer Moving(1);
	}

	class FBroadLayers final : public JPH::BroadPhaseLayerInterface
	{
	public:
		virtual JPH::uint GetNumBroadPhaseLayers() const override { return 2; }
		virtual JPH::BroadPhaseLayer GetBroadPhaseLayer(JPH::ObjectLayer Layer) const override { return Layer == Layers::Still ? Broad::Still : Broad::Moving; }
#if defined(JPH_EXTERNAL_PROFILE) || defined(JPH_PROFILE_ENABLED)
		virtual const char* GetBroadPhaseLayerName(JPH::BroadPhaseLayer Layer) const override { return Layer == Broad::Still ? "Still" : "Moving"; }
#endif
	};

	class FObjectVsBroad final : public JPH::ObjectVsBroadPhaseLayerFilter
	{
	public:
		virtual bool ShouldCollide(JPH::ObjectLayer Layer, JPH::BroadPhaseLayer Other) const override { return Layer == Layers::Moving || Other == Broad::Moving; }
	};

	class FObjectPairs final : public JPH::ObjectLayerPairFilter
	{
	public:
		virtual bool ShouldCollide(JPH::ObjectLayer A, JPH::ObjectLayer B) const override { return A == Layers::Moving || B == Layers::Moving; }
	};

	void JoltTrace(const char* Format, ...)
	{
		char Buffer[1024];
		va_list List;
		va_start(List, Format);
		vsnprintf(Buffer, sizeof(Buffer), Format, List);
		va_end(List);
		UE_LOG(LogClawkuJolt, Log, TEXT("%hs"), Buffer);
	}

	int32 GJoltUsers = 0;

	void JoltStart()
	{
		if (GJoltUsers++ == 0)
		{
			JPH::RegisterDefaultAllocator();
			JPH::Trace = JoltTrace;
			JPH::Factory::sInstance = new JPH::Factory();
			JPH::RegisterTypes();
		}
	}

	void JoltStop()
	{
		if (--GJoltUsers == 0)
		{
			JPH::UnregisterTypes();
			delete JPH::Factory::sInstance;
			JPH::Factory::sInstance = nullptr;
		}
	}
}

struct FClawkuJoltWorld::FImpl
{
	FBroadLayers BroadLayers;
	FObjectVsBroad ObjectVsBroad;
	FObjectPairs ObjectPairs;
	JPH::TempAllocatorImpl Temp{ 32 * 1024 * 1024 };
	JPH::JobSystemThreadPool Jobs{ JPH::cMaxPhysicsJobs, JPH::cMaxPhysicsBarriers, FMath::Clamp(FPlatformMisc::NumberOfCores() - 2, 1, 6) };
	JPH::PhysicsSystem System;
	int32 Bodies = 0;

	uint32 AddStill(const JPH::ShapeSettings& Settings, JPH::RVec3Arg At, float Friction, float Bounce, FString& Error)
	{
		const JPH::ShapeSettings::ShapeResult Result = Settings.Create();
		if (Result.HasError())
		{
			Error = FString(UTF8_TO_TCHAR(Result.GetError().c_str()));
			UE_LOG(LogClawkuJolt, Warning, TEXT("Jolt refused a ground shape: %s"), *Error);
			return 0;
		}
		JPH::BodyCreationSettings Body(Result.Get(), At, JPH::Quat::sIdentity(), JPH::EMotionType::Static, Layers::Still);
		Body.mFriction = Friction;
		Body.mRestitution = Bounce;
		const JPH::BodyID Id = System.GetBodyInterface().CreateAndAddBody(Body, JPH::EActivation::DontActivate);
		if (Id.IsInvalid())
		{
			Error = TEXT("the Jolt world is full");
			return 0;
		}
		++Bodies;
		return Id.GetIndexAndSequenceNumber();
	}
};

FClawkuJoltWorld::FClawkuJoltWorld(const FVector& GravityCm)
{
	JoltStart();
	Impl = new FImpl();
	Impl->System.Init(65536, 0, 65536, 20480, Impl->BroadLayers, Impl->ObjectVsBroad, Impl->ObjectPairs);
	Impl->System.SetGravity(ToJolt(GravityCm));
}

FClawkuJoltWorld::~FClawkuJoltWorld()
{
	delete Impl;
	Impl = nullptr;
	JoltStop();
}

uint32 FClawkuJoltWorld::AddBody(const FClawkuJoltBodyDesc& Desc)
{
	JPH::Ref<JPH::Shape> Shape;
	if (Desc.Shape == 1)
	{
		Shape = new JPH::SphereShape(FMath::Max(0.001f, float(Desc.SizeCm.X * 0.01)));
	}
	else if (Desc.Shape == 2)
	{
		const float Radius = FMath::Max(0.001f, float(Desc.SizeCm.X * 0.01));
		const float HalfHeight = FMath::Max(0.001f, float(Desc.SizeCm.Z * 0.005));
		Shape = new JPH::CylinderShape(HalfHeight, Radius, FMath::Min(JPH::cDefaultConvexRadius, FMath::Min(Radius, HalfHeight) * 0.5f));
	}
	else
	{
		const JPH::Vec3 Half = JPH::Vec3::sMax(ToJolt(Desc.SizeCm * 0.5), JPH::Vec3::sReplicate(0.001f));
		Shape = new JPH::BoxShape(Half, FMath::Min(JPH::cDefaultConvexRadius, Half.ReduceMin() * 0.5f));
	}
	JPH::BodyCreationSettings Body(Shape, JPH::RVec3(ToJolt(Desc.LocationCm)), ToJolt(Desc.Rotation), JPH::EMotionType::Dynamic, Layers::Moving);
	Body.mFriction = Desc.Friction;
	Body.mRestitution = Desc.Bounce;
	Body.mLinearDamping = Desc.LinearDamping;
	Body.mAngularDamping = Desc.AngularDamping;
	Body.mLinearVelocity = ToJolt(Desc.VelocityCm);
	Body.mOverrideMassProperties = JPH::EOverrideMassProperties::CalculateInertia;
	Body.mMassPropertiesOverride.mMass = FMath::Max(0.001f, Desc.MassKg);
	const JPH::BodyID Id = Impl->System.GetBodyInterface().CreateAndAddBody(Body, JPH::EActivation::Activate);
	if (Id.IsInvalid())
	{
		Error = TEXT("the Jolt world is full");
		return 0;
	}
	++Impl->Bodies;
	return Id.GetIndexAndSequenceNumber();
}

uint32 FClawkuJoltWorld::AddStaticMesh(const TArray<FVector>& VerticesCm, const TArray<int32>& Indices, float Friction, float Bounce)
{
	if (VerticesCm.Num() < 3 || Indices.Num() < 3)
	{
		return 0;
	}
	JPH::VertexList Vertices;
	Vertices.reserve(VerticesCm.Num());
	for (const FVector& V : VerticesCm)
	{
		const JPH::Vec3 P = ToJolt(V);
		Vertices.push_back(JPH::Float3(P.GetX(), P.GetY(), P.GetZ()));
	}
	JPH::IndexedTriangleList Triangles;
	Triangles.reserve(Indices.Num() / 3);
	for (int32 I = 0; I + 2 < Indices.Num(); I += 3)
	{
		Triangles.push_back(JPH::IndexedTriangle(uint32(Indices[I]), uint32(Indices[I + 1]), uint32(Indices[I + 2]), 0));
	}
	const JPH::MeshShapeSettings Settings(MoveTemp(Vertices), MoveTemp(Triangles));
	return Impl->AddStill(Settings, JPH::RVec3::sZero(), Friction, Bounce, Error);
}

uint32 FClawkuJoltWorld::AddStaticHull(const TArray<FVector>& PointsCm, float Friction, float Bounce)
{
	if (PointsCm.Num() < 4)
	{
		return 0;
	}
	// The hull is kept around its own middle, which keeps its numbers small far from the level's origin.
	FVector Middle = FVector::ZeroVector;
	for (const FVector& P : PointsCm)
	{
		Middle += P;
	}
	Middle /= double(PointsCm.Num());
	JPH::Array<JPH::Vec3> Points;
	Points.reserve(PointsCm.Num());
	for (const FVector& P : PointsCm)
	{
		Points.push_back(ToJolt(P - Middle));
	}
	const JPH::ConvexHullShapeSettings Settings(Points, 0.02f);
	return Impl->AddStill(Settings, JPH::RVec3(ToJolt(Middle)), Friction, Bounce, Error);
}

uint32 FClawkuJoltWorld::AddStaticSphere(const FVector& CentreCm, float RadiusCm, float Friction, float Bounce)
{
	const JPH::SphereShapeSettings Settings(FMath::Max(0.001f, RadiusCm * 0.01f));
	return Impl->AddStill(Settings, JPH::RVec3(ToJolt(CentreCm)), Friction, Bounce, Error);
}

uint32 FClawkuJoltWorld::AddStaticHeights(const TArray<float>& HeightsCm, int32 Count, const FVector2D& OriginCm, const FVector2D& SpacingCm, float Friction, float Bounce)
{
	if (Count < 4 || HeightsCm.Num() != Count * Count)
	{
		return 0;
	}
	TArray<float> Metres;
	Metres.SetNumUninitialized(HeightsCm.Num());
	for (int32 I = 0; I < HeightsCm.Num(); ++I)
	{
		Metres[I] = HeightsCm[I] == FLT_MAX ? JPH::HeightFieldShapeConstants::cNoCollisionValue : HeightsCm[I] * 0.01f;
	}
	// Jolt's field runs over its X and Z, which are the engine's X and Y.
	const JPH::Vec3 Offset(float(OriginCm.X * 0.01), 0.0f, float(OriginCm.Y * 0.01));
	const JPH::Vec3 Scale(float(SpacingCm.X * 0.01), 1.0f, float(SpacingCm.Y * 0.01));
	JPH::HeightFieldShapeSettings Settings(Metres.GetData(), Offset, Scale, uint32(Count));
	return Impl->AddStill(Settings, JPH::RVec3::sZero(), Friction, Bounce, Error);
}

void FClawkuJoltWorld::Remove(uint32 Body)
{
	const JPH::BodyID Id(Body);
	JPH::BodyInterface& Bodies = Impl->System.GetBodyInterface();
	if (Body != 0 && Bodies.IsAdded(Id))
	{
		Bodies.RemoveBody(Id);
		Bodies.DestroyBody(Id);
		--Impl->Bodies;
	}
}

void FClawkuJoltWorld::WakeIn(const FBox& BoxCm)
{
	const JPH::Vec3 A = ToJolt(BoxCm.Min), B = ToJolt(BoxCm.Max);
	Impl->System.GetBodyInterface().ActivateBodiesInAABox(JPH::AABox(JPH::Vec3::sMin(A, B), JPH::Vec3::sMax(A, B)), JPH::BroadPhaseLayerFilter(), JPH::ObjectLayerFilter());
}

void FClawkuJoltWorld::Step(float Seconds)
{
	Impl->System.Update(Seconds, 1, &Impl->Temp, &Impl->Jobs);
}

bool FClawkuJoltWorld::Read(uint32 Body, FVector& OutLocationCm, FQuat& OutRotation) const
{
	const JPH::BodyID Id(Body);
	const JPH::BodyInterface& Bodies = Impl->System.GetBodyInterface();
	if (Body == 0 || !Bodies.IsAdded(Id))
	{
		return false;
	}
	JPH::RVec3 Position;
	JPH::Quat Rotation;
	Bodies.GetPositionAndRotation(Id, Position, Rotation);
	OutLocationCm = ToEngine(JPH::Vec3(Position));
	OutRotation = ToEngine(Rotation);
	return true;
}

FVector FClawkuJoltWorld::VelocityCm(uint32 Body) const
{
	return Body ? ToEngine(Impl->System.GetBodyInterface().GetLinearVelocity(JPH::BodyID(Body))) : FVector::ZeroVector;
}

void FClawkuJoltWorld::SetVelocityCm(uint32 Body, const FVector& Velocity)
{
	if (Body)
	{
		Impl->System.GetBodyInterface().SetLinearVelocity(JPH::BodyID(Body), ToJolt(Velocity));
	}
}

void FClawkuJoltWorld::AddImpulse(uint32 Body, const FVector& ImpulseKgCm)
{
	if (Body)
	{
		Impl->System.GetBodyInterface().AddImpulse(JPH::BodyID(Body), ToJolt(ImpulseKgCm));
	}
}

bool FClawkuJoltWorld::IsActive(uint32 Body) const
{
	return Body != 0 && Impl->System.GetBodyInterface().IsActive(JPH::BodyID(Body));
}

int32 FClawkuJoltWorld::NumBodies() const
{
	return Impl->Bodies;
}

int32 FClawkuJoltWorld::NumActive() const
{
	return int32(Impl->System.GetNumActiveBodies(JPH::EBodyType::RigidBody));
}

FString FClawkuJoltWorld::Version()
{
	return FString::Printf(TEXT("%d.%d.%d"), JPH_VERSION_MAJOR, JPH_VERSION_MINOR, JPH_VERSION_PATCH);
}
