#pragma once

#include "CoreMinimal.h"

// One Jolt physics world, spoken to in the engine's own units (centimetres, Z up). Nothing of Jolt shows through
// this header. Bodies are named by a number; 0 is "no body".

struct FClawkuJoltBodyDesc
{
	// 0 box (Size = full size), 1 sphere (Size.X = radius), 2 cylinder standing on Z (Size.X = radius, Size.Z = height)
	int32 Shape = 0;
	FVector SizeCm = FVector(100.0);
	FVector LocationCm = FVector::ZeroVector;
	FQuat Rotation = FQuat::Identity;
	FVector VelocityCm = FVector::ZeroVector;
	float MassKg = 1.0f;
	float Friction = 0.6f;
	float Bounce = 0.0f;
	float LinearDamping = 0.0f;
	float AngularDamping = 0.05f;
};

class FClawkuJoltWorld
{
public:
	explicit FClawkuJoltWorld(const FVector& GravityCm);
	~FClawkuJoltWorld();

	uint32 AddBody(const FClawkuJoltBodyDesc& Desc);
	// Static ground. Positions are in world space.
	uint32 AddStaticMesh(const TArray<FVector>& VerticesCm, const TArray<int32>& Indices, float Friction, float Bounce);
	uint32 AddStaticHull(const TArray<FVector>& PointsCm, float Friction, float Bounce);
	uint32 AddStaticSphere(const FVector& CentreCm, float RadiusCm, float Friction, float Bounce);
	// Heights[Y * Count + X] is the ground's Z at Origin + (X, Y) * Spacing; a height of FLT_MAX is a hole.
	uint32 AddStaticHeights(const TArray<float>& HeightsCm, int32 Count, const FVector2D& OriginCm, const FVector2D& SpacingCm, float Friction, float Bounce);
	void Remove(uint32 Body);
	// Bodies asleep on ground that has just changed under them are woken.
	void WakeIn(const FBox& BoxCm);

	void Step(float Seconds);
	bool Read(uint32 Body, FVector& OutLocationCm, FQuat& OutRotation) const;
	FVector VelocityCm(uint32 Body) const;
	void SetVelocityCm(uint32 Body, const FVector& Velocity);
	void AddImpulse(uint32 Body, const FVector& ImpulseKgCm);
	bool IsActive(uint32 Body) const;
	int32 NumBodies() const;
	int32 NumActive() const;
	const FString& LastError() const { return Error; }

	static FString Version();

private:
	struct FImpl;
	FImpl* Impl = nullptr;
	FString Error;
};
