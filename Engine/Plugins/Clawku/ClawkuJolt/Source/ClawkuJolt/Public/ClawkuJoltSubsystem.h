#pragma once

#include "CoreMinimal.h"
#include "Subsystems/WorldSubsystem.h"

#include "ClawkuJoltSubsystem.generated.h"

class FClawkuJoltWorld;
class UClawkuJoltBodyComponent;
class UPrimitiveComponent;

// The Jolt physics world of a level that is playing. It exists once a Jolt body component has begun play. On its
// first step it takes in the level's still ground: landscapes (as height fields), dynamic mesh components such as
// the voxel ground (as triangle meshes, taken in again whenever their mesh changes), the simple collision of every
// other component that blocks physics bodies (boxes, spheres, capsules and hulls) and, for a static mesh without
// simple collision, its triangles. A movable component is taken in where it stands and again when it has moved;
// what belongs to a pawn is left out. It steps at a fixed 60 a second and moves the actors.
//
// Jolt bodies and the engine's own simulated bodies (Chaos) do not push each other.
UCLASS()
class CLAWKUJOLT_API UClawkuJoltSubsystem : public UTickableWorldSubsystem
{
	GENERATED_BODY()

public:
	virtual bool DoesSupportWorldType(const EWorldType::Type WorldType) const override;
	virtual void Deinitialize() override;
	virtual void Tick(float DeltaTime) override;
	virtual TStatId GetStatId() const override;

	void Register(UClawkuJoltBodyComponent* Component);
	void Unregister(UClawkuJoltBodyComponent* Component);
	FClawkuJoltWorld* GetJolt() const { return Jolt; }

	UFUNCTION(BlueprintCallable, Category = "Jolt")
	FString GetEngineName() const;

	UFUNCTION(BlueprintCallable, Category = "Jolt")
	int32 GetBodyCount() const { return Bodies.Num(); }

	// Pieces of still ground Jolt holds, and how many components it could not take in (no simple collision).
	UFUNCTION(BlueprintCallable, Category = "Jolt")
	int32 GetGroundCount() const;

	UFUNCTION(BlueprintCallable, Category = "Jolt")
	int32 GetSkippedCount() const { return Skipped; }

	// One line for every component with collision that was looked at: what Jolt took of it, or why it took nothing.
	UFUNCTION(BlueprintCallable, Category = "Jolt")
	TArray<FString> GetGroundReport() const { return Report; }

	UFUNCTION(BlueprintCallable, Category = "Jolt")
	int32 GetAwakeCount() const;

	// Take an actor's collision in again after it has changed (dynamic mesh components do this by themselves).
	UFUNCTION(BlueprintCallable, Category = "Jolt")
	void RefreshActor(AActor* Actor);

private:
	void TakeInLevel();
	void TakeIn(UPrimitiveComponent* Component);
	void TakeInLandscape(class ALandscapeProxy* Landscape);
	void Drop(UPrimitiveComponent* Component);

	FClawkuJoltWorld* Jolt = nullptr;
	TArray<TWeakObjectPtr<UClawkuJoltBodyComponent>> Bodies;
	TMap<TWeakObjectPtr<UObject>, TArray<uint32>> Ground;
	TSet<TWeakObjectPtr<UPrimitiveComponent>> Changed;
	TSet<TWeakObjectPtr<UPrimitiveComponent>> Watched;
	TMap<TWeakObjectPtr<UPrimitiveComponent>, FTransform> Standing;
	bool bLevelTaken = false;
	double Owed = 0.0;
	int32 Skipped = 0;
	TArray<FString> Report;
	void Tell(const UObject* What, const TCHAR* Outcome);
};
