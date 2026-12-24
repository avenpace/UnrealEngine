#include "ClawkuJoltSubsystem.h"

#include "ClawkuJoltBodyComponent.h"
#include "ClawkuJoltWorld.h"
#include "Components/DynamicMeshComponent.h"
#include "Components/StaticMeshComponent.h"
#include "DynamicMesh/DynamicMesh3.h"
#include "Engine/StaticMesh.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "GameFramework/Actor.h"
#include "GameFramework/Pawn.h"
#include "LandscapeProxy.h"
#include "Modules/ModuleManager.h"
#include "PhysicalMaterials/PhysicalMaterial.h"
#include "PhysicsEngine/BodySetup.h"
#include "StaticMeshResources.h"
#include "Stats/Stats.h"

IMPLEMENT_MODULE(FDefaultModuleImpl, ClawkuJolt)

namespace
{
	const double StepSeconds = 1.0 / 60.0;
	const int32 MostStepsAFrame = 8;

	void SurfaceOf(const UPrimitiveComponent* Component, float& Friction, float& Bounce)
	{
		Friction = 0.7f;
		Bounce = 0.0f;
		// Not every component has a body of the engine's own (or a body setup behind it) to ask.
		const FBodyInstance* Instance = Component ? Component->GetBodyInstance() : nullptr;
		UPrimitiveComponent* Asked = const_cast<UPrimitiveComponent*>(Component);
		if (const UPhysicalMaterial* Material = Instance && Asked->GetBodySetup() ? Instance->GetSimplePhysicalMaterial() : nullptr)
		{
			Friction = Material->Friction;
			Bounce = Material->Restitution;
		}
	}
}

bool UClawkuJoltSubsystem::DoesSupportWorldType(const EWorldType::Type WorldType) const
{
	return WorldType == EWorldType::Game || WorldType == EWorldType::PIE;
}

void UClawkuJoltSubsystem::Deinitialize()
{
	for (const TWeakObjectPtr<UClawkuJoltBodyComponent>& Body : Bodies)
	{
		if (Body.IsValid())
		{
			Body->Body = 0;
		}
	}
	Bodies.Reset();
	Ground.Reset();
	delete Jolt;
	Jolt = nullptr;
	Super::Deinitialize();
}

TStatId UClawkuJoltSubsystem::GetStatId() const
{
	RETURN_QUICK_DECLARE_CYCLE_STAT(UClawkuJoltSubsystem, STATGROUP_Tickables);
}

FString UClawkuJoltSubsystem::GetEngineName() const
{
	return FString::Printf(TEXT("Jolt Physics %s"), *FClawkuJoltWorld::Version());
}

int32 UClawkuJoltSubsystem::GetGroundCount() const
{
	int32 Count = 0;
	for (const TPair<TWeakObjectPtr<UObject>, TArray<uint32>>& Pair : Ground)
	{
		Count += Pair.Value.Num();
	}
	return Count;
}

int32 UClawkuJoltSubsystem::GetAwakeCount() const
{
	return Jolt ? Jolt->NumActive() : 0;
}

void UClawkuJoltSubsystem::Register(UClawkuJoltBodyComponent* Component)
{
	const AActor* Owner = Component ? Component->GetOwner() : nullptr;
	if (!Owner)
	{
		return;
	}
	if (!Jolt)
	{
		Jolt = new FClawkuJoltWorld(FVector(0.0, 0.0, GetWorld()->GetGravityZ()));
	}
	FClawkuJoltBodyDesc Desc;
	Desc.Shape = int32(Component->Shape);
	Desc.SizeCm = Component->Size;
	Desc.LocationCm = Owner->GetActorLocation();
	Desc.Rotation = Owner->GetActorQuat();
	Desc.VelocityCm = Component->StartVelocity;
	Desc.MassKg = Component->MassKg;
	Desc.Friction = Component->Friction;
	Desc.Bounce = Component->Bounce;
	Desc.LinearDamping = Component->LinearDamping;
	Desc.AngularDamping = Component->AngularDamping;
	Component->Body = Jolt->AddBody(Desc);
	if (Component->Body)
	{
		Bodies.Add(Component);
	}
}

void UClawkuJoltSubsystem::Unregister(UClawkuJoltBodyComponent* Component)
{
	if (Component && Component->Body && Jolt)
	{
		Jolt->Remove(Component->Body);
	}
	if (Component)
	{
		Component->Body = 0;
		Bodies.Remove(Component);
	}
}

void UClawkuJoltSubsystem::Tell(const UObject* What, const TCHAR* Outcome)
{
	if (Report.Num() < 400)
	{
		const AActor* Owner = Cast<AActor>(What) ? Cast<AActor>(What) : (Cast<UActorComponent>(What) ? Cast<UActorComponent>(What)->GetOwner() : nullptr);
		Report.Add(FString::Printf(TEXT("%s / %s (%s): %s"), Owner ? *Owner->GetActorNameOrLabel() : TEXT("-"), *What->GetName(), *What->GetClass()->GetName(), Outcome));
	}
}

void UClawkuJoltSubsystem::Drop(UPrimitiveComponent* Component)
{
	if (TArray<uint32>* Held = Ground.Find(Component))
	{
		for (const uint32 Body : *Held)
		{
			Jolt->Remove(Body);
		}
		Ground.Remove(Component);
	}
}

void UClawkuJoltSubsystem::TakeIn(UPrimitiveComponent* Component)
{
	if (!Jolt || !Component || !Component->IsRegistered())
	{
		return;
	}
	Drop(Component);
	if (Component->GetCollisionEnabled() == ECollisionEnabled::NoCollision)
	{
		return;
	}
	if (Component->GetCollisionResponseToChannel(ECC_PhysicsBody) != ECR_Block || Component->IsSimulatingPhysics())
	{
		Tell(Component, Component->IsSimulatingPhysics() ? TEXT("left to Chaos, which simulates it") : TEXT("does not block physics bodies"));
		return;
	}
	float Friction, Bounce;
	SurfaceOf(Component, Friction, Bounce);
	const FTransform ToWorld = Component->GetComponentTransform();
	TArray<uint32> Held;

	if (UDynamicMeshComponent* Dynamic = Cast<UDynamicMeshComponent>(Component))
	{
		const UE::Geometry::FDynamicMesh3* Mesh = Dynamic->GetMesh();
		if (Mesh && Mesh->TriangleCount() > 0)
		{
			TArray<FVector> Vertices;
			TArray<int32> Indices;
			TArray<int32> Slot;
			Slot.Init(-1, Mesh->MaxVertexID());
			Indices.Reserve(Mesh->TriangleCount() * 3);
			for (const int32 Triangle : Mesh->TriangleIndicesItr())
			{
				const UE::Geometry::FIndex3i Corners = Mesh->GetTriangle(Triangle);
				for (int32 C = 0; C < 3; ++C)
				{
					int32& At = Slot[Corners[C]];
					if (At < 0)
					{
						At = Vertices.Add(ToWorld.TransformPosition(FVector(Mesh->GetVertex(Corners[C]))));
					}
					Indices.Add(At);
				}
			}
			if (const uint32 Body = Jolt->AddStaticMesh(Vertices, Indices, Friction, Bounce))
			{
				Held.Add(Body);
			}
		}
		if (!Watched.Contains(Dynamic))
		{
			Watched.Add(Dynamic);
			TWeakObjectPtr<UPrimitiveComponent> Weak(Dynamic);
			Dynamic->OnMeshChanged.AddWeakLambda(this, [this, Weak]() { Changed.Add(Weak); });
		}
	}
	else if (Component->Mobility != EComponentMobility::Movable || !Cast<APawn>(Component->GetOwner()))
	{
		// A movable thing that simulates nothing is ground too, where it stands; if it is moved later it is taken in
		// again where it then stands. What belongs to a pawn moves all the time and is left out.
		if (Component->Mobility == EComponentMobility::Movable)
		{
			Standing.Add(Component, ToWorld);
		}
		const UBodySetup* Setup = Component->GetBodySetup();
		if ((!Setup || Setup->AggGeom.GetElementCount() == 0) && !Component->IsA<UStaticMeshComponent>())
		{
			Tell(Component, TEXT("no collision shape of its own"));
			return;
		}
		if (!Setup || Setup->AggGeom.GetElementCount() == 0)
		{
			// No simple collision: a static mesh is taken in by its own triangles (its most detailed level). In a packaged
			// game that needs the mesh to keep its data readable (Allow CPU Access).
			const UStaticMeshComponent* MeshComponent = Cast<UStaticMeshComponent>(Component);
			const UStaticMesh* Mesh = MeshComponent ? MeshComponent->GetStaticMesh() : nullptr;
			const FStaticMeshRenderData* Data = Mesh ? Mesh->GetRenderData() : nullptr;
			if (!Data || Data->LODResources.Num() == 0 || (!GIsEditor && !Mesh->bAllowCPUAccess))
			{
				++Skipped;
				Tell(Component, TEXT("NOT TAKEN IN: no simple collision and no mesh data to read"));
				return;
			}
			const FStaticMeshLODResources& Lod = Data->LODResources[0];
			const FPositionVertexBuffer& Positions = Lod.VertexBuffers.PositionVertexBuffer;
			TArray<uint32> Read;
			Lod.IndexBuffer.GetCopy(Read);
			if (Positions.GetNumVertices() < 3 || Read.Num() < 3)
			{
				++Skipped;
				Tell(Component, TEXT("NOT TAKEN IN: its mesh has no triangles to read"));
				return;
			}
			TArray<FVector> Vertices;
			Vertices.Reserve(Positions.GetNumVertices());
			for (uint32 I = 0; I < Positions.GetNumVertices(); ++I)
			{
				Vertices.Add(ToWorld.TransformPosition(FVector(Positions.VertexPosition(I))));
			}
			TArray<int32> Indices;
			Indices.Reserve(Read.Num());
			for (const uint32 Index : Read)
			{
				Indices.Add(int32(Index));
			}
			if (const uint32 Body = Jolt->AddStaticMesh(Vertices, Indices, Friction, Bounce))
			{
				Ground.Add(Component, { Body });
				Tell(Component, TEXT("taken in by its triangles"));
			}
			else
			{
				++Skipped;
				Tell(Component, TEXT("NOT TAKEN IN: Jolt refused its triangles"));
			}
			return;
		}
		for (const FKBoxElem& Box : Setup->AggGeom.BoxElems)
		{
			const FTransform Local = Box.GetTransform();
			TArray<FVector> Points;
			for (int32 I = 0; I < 8; ++I)
			{
				const FVector Corner((I & 1 ? 0.5 : -0.5) * Box.X, (I & 2 ? 0.5 : -0.5) * Box.Y, (I & 4 ? 0.5 : -0.5) * Box.Z);
				Points.Add(ToWorld.TransformPosition(Local.TransformPosition(Corner)));
			}
			if (const uint32 Body = Jolt->AddStaticHull(Points, Friction, Bounce))
			{
				Held.Add(Body);
			}
		}
		for (const FKConvexElem& Hull : Setup->AggGeom.ConvexElems)
		{
			const FTransform Local = Hull.GetTransform();
			TArray<FVector> Points;
			for (const FVector& Vertex : Hull.VertexData)
			{
				Points.Add(ToWorld.TransformPosition(Local.TransformPosition(Vertex)));
			}
			if (const uint32 Body = Jolt->AddStaticHull(Points, Friction, Bounce))
			{
				Held.Add(Body);
			}
		}
		const double Widest = ToWorld.GetScale3D().GetAbsMax();
		for (const FKSphereElem& Sphere : Setup->AggGeom.SphereElems)
		{
			if (const uint32 Body = Jolt->AddStaticSphere(ToWorld.TransformPosition(Sphere.Center), float(Sphere.Radius * Widest), Friction, Bounce))
			{
				Held.Add(Body);
			}
		}
		for (const FKSphylElem& Capsule : Setup->AggGeom.SphylElems)
		{
			// A capsule is the hull of two rings of points and its two tips, taken through the component's own scale.
			const FTransform Local = Capsule.GetTransform();
			TArray<FVector> Points;
			for (int32 End = -1; End <= 1; End += 2)
			{
				const FVector Middle(0.0, 0.0, End * Capsule.Length * 0.5);
				Points.Add(ToWorld.TransformPosition(Local.TransformPosition(Middle + FVector(0.0, 0.0, End * Capsule.Radius))));
				for (int32 Ring = 0; Ring < 2; ++Ring)
				{
					const double Lift = Ring * 0.7071, Out = Ring ? 0.7071 : 1.0;
					for (int32 I = 0; I < 12; ++I)
					{
						const double Angle = I * UE_TWO_PI / 12.0;
						Points.Add(ToWorld.TransformPosition(Local.TransformPosition(Middle + FVector(FMath::Cos(Angle) * Out, FMath::Sin(Angle) * Out, End * Lift) * Capsule.Radius)));
					}
				}
			}
			if (const uint32 Body = Jolt->AddStaticHull(Points, Friction, Bounce))
			{
				Held.Add(Body);
			}
		}
	}
	if (Held.Num() == 0)
	{
		Tell(Component, Cast<APawn>(Component->GetOwner()) ? TEXT("part of a pawn, which moves: not ground") : TEXT("nothing to take in"));
	}
	if (Held.Num() > 0)
	{
		Tell(Component, *FString::Printf(TEXT("taken in as %d piece(s)"), Held.Num()));
		Ground.Add(Component, MoveTemp(Held));
		Jolt->WakeIn(Component->Bounds.GetBox().ExpandBy(100.0));
	}
}

void UClawkuJoltSubsystem::TakeInLandscape(ALandscapeProxy* Landscape)
{
	FVector Origin, Extent;
	Landscape->GetActorBounds(false, Origin, Extent);
	const FVector Scale = Landscape->GetActorScale3D().GetAbs();
	if (Extent.X <= 0.0 || Extent.Y <= 0.0 || Scale.X <= 0.0 || Scale.Y <= 0.0)
	{
		return;
	}
	const FVector Low = Origin - Extent;
	const int32 CountX = FMath::RoundToInt32(Extent.X * 2.0 / Scale.X) + 1;
	const int32 CountY = FMath::RoundToInt32(Extent.Y * 2.0 / Scale.Y) + 1;
	// Jolt's field is square, in whole blocks of two; what lies beyond the landscape is left as holes.
	const int32 Count = FMath::Max(4, ((FMath::Max(CountX, CountY) + 1) / 2) * 2);
	TArray<float> Heights;
	Heights.Init(FLT_MAX, Count * Count);
	int32 Found = 0;
	for (int32 Y = 0; Y < CountY; ++Y)
	{
		for (int32 X = 0; X < CountX; ++X)
		{
			// The outermost samples are read a hair inside the landscape's edge.
			const FVector At(FMath::Clamp(Low.X + X * Scale.X, Low.X + 0.5, Low.X + Extent.X * 2.0 - 0.5), FMath::Clamp(Low.Y + Y * Scale.Y, Low.Y + 0.5, Low.Y + Extent.Y * 2.0 - 0.5), 0.0);
			const TOptional<float> Height = Landscape->GetHeightAtLocation(At, EHeightfieldSource::Complex);
			if (Height.IsSet())
			{
				Heights[Y * Count + X] = Height.GetValue();
				++Found;
			}
		}
	}
	if (Found == 0)
	{
		++Skipped;
		Tell(Landscape, TEXT("NOT TAKEN IN: the landscape gave no heights"));
		return;
	}
	float Friction = 0.7f, Bounce = 0.0f;
	if (const UPhysicalMaterial* Material = Landscape->DefaultPhysMaterial)
	{
		Friction = Material->Friction;
		Bounce = Material->Restitution;
	}
	if (const uint32 Body = Jolt->AddStaticHeights(Heights, Count, FVector2D(Low.X, Low.Y), FVector2D(Scale.X, Scale.Y), Friction, Bounce))
	{
		Ground.Add(Landscape, { Body });
		Tell(Landscape, *FString::Printf(TEXT("taken in as a height field of %d x %d samples"), CountX, CountY));
	}
}

void UClawkuJoltSubsystem::RefreshActor(AActor* Actor)
{
	if (!Jolt || !Actor || !bLevelTaken)
	{
		return;
	}
	if (ALandscapeProxy* Landscape = Cast<ALandscapeProxy>(Actor))
	{
		if (TArray<uint32>* Held = Ground.Find(Landscape))
		{
			for (const uint32 Body : *Held)
			{
				Jolt->Remove(Body);
			}
			Ground.Remove(Landscape);
		}
		TakeInLandscape(Landscape);
		return;
	}
	if (Actor->FindComponentByClass<UClawkuJoltBodyComponent>())
	{
		return;
	}
	TInlineComponentArray<UPrimitiveComponent*> Components(Actor);
	for (UPrimitiveComponent* Component : Components)
	{
		TakeIn(Component);
	}
}

void UClawkuJoltSubsystem::TakeInLevel()
{
	bLevelTaken = true;
	for (TActorIterator<AActor> It(GetWorld()); It; ++It)
	{
		RefreshActor(*It);
	}
}

void UClawkuJoltSubsystem::Tick(float DeltaTime)
{
	Super::Tick(DeltaTime);
	if (!Jolt || !GetWorld() || GetWorld()->IsPaused())
	{
		return;
	}
	if (!bLevelTaken)
	{
		TakeInLevel();
	}
	if (Changed.Num() > 0)
	{
		const TSet<TWeakObjectPtr<UPrimitiveComponent>> Now = MoveTemp(Changed);
		Changed.Reset();
		for (const TWeakObjectPtr<UPrimitiveComponent>& Component : Now)
		{
			if (Component.IsValid())
			{
				TakeIn(Component.Get());
			}
		}
	}
	for (auto It = Standing.CreateIterator(); It; ++It)
	{
		UPrimitiveComponent* Component = It.Key().Get();
		if (!Component)
		{
			It.RemoveCurrent();
		}
		else if (!Component->GetComponentTransform().Equals(It.Value(), 0.01))
		{
			It.Value() = Component->GetComponentTransform();
			Changed.Add(Component);
		}
	}
	Owed += DeltaTime;
	int32 Steps = 0;
	while (Owed >= StepSeconds - 1e-6 && Steps < MostStepsAFrame)
	{
		Jolt->Step(float(StepSeconds));
		Owed -= StepSeconds;
		++Steps;
	}
	if (Steps == MostStepsAFrame)
	{
		Owed = 0.0; // a long hitch is not caught up on
	}
	if (Steps == 0)
	{
		return;
	}
	for (int32 I = Bodies.Num() - 1; I >= 0; --I)
	{
		UClawkuJoltBodyComponent* Body = Bodies[I].Get();
		AActor* Owner = Body ? Body->GetOwner() : nullptr;
		if (!Owner)
		{
			Bodies.RemoveAtSwap(I);
			continue;
		}
		FVector Location;
		FQuat Rotation;
		if (Jolt->Read(Body->Body, Location, Rotation))
		{
			Owner->SetActorLocationAndRotation(Location, Rotation, false, nullptr, ETeleportType::TeleportPhysics);
		}
	}
}
