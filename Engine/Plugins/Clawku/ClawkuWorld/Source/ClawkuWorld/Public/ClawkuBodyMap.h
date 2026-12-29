#pragma once

#include "CoreMinimal.h"
#include "Engine/EngineTypes.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "ClawkuBodyMap.generated.h"

class AActor;

USTRUCT(BlueprintType)
struct CLAWKUWORLD_API FClawkuBody
{
	GENERATED_BODY()

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Body")
	float RadiusCm = 40.f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Body")
	float HeightCm = 184.f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Body")
	float StepCm = 45.f;

	/** Maximum rise from standing. Zero allows steps only. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Body")
	float JumpCm = 0.f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Body")
	float FloorAngleDeg = 44.76f;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Body")
	TEnumAsByte<ECollisionChannel> Channel = ECC_Pawn;

	/** Supplies the body's responses to other channels. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Body")
	FName Profile = TEXT("Pawn");
};

UCLASS()
class CLAWKUWORLD_API UClawkuBodyMap : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	/**
	 * Spread from each seed in order, recording places, stops and nearby meshes at Base (without extension).
	 * Distances are in cm. Within limits the grid in world XY. An empty array leaves it unrestricted.
	 */
	UFUNCTION(BlueprintCallable, Category = "Clawku|World", meta = (WorldContext = "WorldContext"))
	static FString Survey(UObject* WorldContext, const FString& Base, const TArray<FVector>& Seeds, const TArray<FString>& SeedNames,
		const TArray<AActor*>& Movers, FClawkuBody Body, float Cell, float LowZ, const TArray<FBox2D>& Within, int32 Most);
};
