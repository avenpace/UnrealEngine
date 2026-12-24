#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "ClawkuWorldLibrary.generated.h"

/** What a built world needs from the engine that scripts cannot reach. */
UCLASS()
class CLAWKUWORLD_API UClawkuWorldLibrary : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	/**
	 * Set the walker's size and the bake's cell on every navigation mesh of the world, bake now (the call returns when
	 * the bake is done) and return how many tiles hold navigation. Sizes in centimetres; a value of zero or less
	 * keeps what the mesh has.
	 */
	UFUNCTION(BlueprintCallable, Category = "Clawku|World", meta = (WorldContext = "WorldContextObject"))
	static int32 BuildNavigation(UObject* WorldContextObject, float AgentRadiusCm, float AgentHeightCm, float MaxSlopeDeg, float MaxStepCm, float CellCm);
};
