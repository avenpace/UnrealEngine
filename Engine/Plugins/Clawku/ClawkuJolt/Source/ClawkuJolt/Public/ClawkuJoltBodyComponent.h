#pragma once

#include "Components/ActorComponent.h"
#include "CoreMinimal.h"

#include "ClawkuJoltBodyComponent.generated.h"

UENUM(BlueprintType)
enum class EClawkuJoltShape : uint8
{
	Box,
	Sphere,
	Cylinder,
};

// Put on an actor to have Jolt Physics move it while the level plays. The actor's own components must not simulate
// physics themselves; they are carried along, so traces and characters still meet them where Jolt has put the actor.
UCLASS(ClassGroup = (Clawku), meta = (BlueprintSpawnableComponent))
class CLAWKUJOLT_API UClawkuJoltBodyComponent : public UActorComponent
{
	GENERATED_BODY()

public:
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Jolt")
	EClawkuJoltShape Shape = EClawkuJoltShape::Box;

	// Box: full size. Sphere: X is the radius. Cylinder (standing on Z): X is the radius, Z the height. Centimetres.
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Jolt")
	FVector Size = FVector(100.0);

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Jolt", meta = (ClampMin = "0.001"))
	float MassKg = 1.0f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Jolt", meta = (ClampMin = "0.0"))
	float Friction = 0.6f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Jolt", meta = (ClampMin = "0.0", ClampMax = "1.0"))
	float Bounce = 0.0f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Jolt", meta = (ClampMin = "0.0"))
	float LinearDamping = 0.0f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Jolt", meta = (ClampMin = "0.0"))
	float AngularDamping = 0.05f;

	// Centimetres a second, at the moment play begins.
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Jolt")
	FVector StartVelocity = FVector::ZeroVector;

	// Gives an actor a Jolt body (in the editor: one that is saved with the level).
	UFUNCTION(BlueprintCallable, Category = "Jolt")
	static UClawkuJoltBodyComponent* AddTo(AActor* Actor);

	UFUNCTION(BlueprintCallable, Category = "Jolt")
	FVector GetVelocity() const;

	UFUNCTION(BlueprintCallable, Category = "Jolt")
	void SetVelocity(FVector Velocity);

	// Kilogram centimetres a second, through the body's middle.
	UFUNCTION(BlueprintCallable, Category = "Jolt")
	void AddImpulse(FVector Impulse);

	UFUNCTION(BlueprintCallable, Category = "Jolt")
	bool IsAsleep() const;

	// The number Jolt knows this body by while the level plays; 0 before and after.
	UFUNCTION(BlueprintCallable, Category = "Jolt")
	int64 GetBodyId() const { return int64(Body); }

	virtual void BeginPlay() override;
	virtual void EndPlay(const EEndPlayReason::Type Reason) override;

	uint32 Body = 0;
};
