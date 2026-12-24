#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Actor.h"
#include "ClawkuVoxelGround.generated.h"

class UDynamicMeshComponent;
class UMaterialInterface;

/** A box of voxel corners, both ends included. */
struct FClawkuCorners
{
	FIntVector Min = FIntVector::ZeroValue;
	FIntVector Max = FIntVector(-1, -1, -1);
};

/** One dig or fill, in world centimetres. A sphere uses Size.X as its radius; a box uses Size as its full size. */
USTRUCT(BlueprintType)
struct FClawkuVoxelEdit
{
	GENERATED_BODY()

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Voxel")
	bool bFill = false;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Voxel")
	bool bBox = false;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Voxel")
	FVector At = FVector::ZeroVector;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Voxel")
	FVector Size = FVector(100.0);
};

/**
 * A block of ground made of voxels that can be dug and filled while the game plays.
 *
 * The actor sits at the block's lowest corner. The block is Cells voxels of VoxelCm each: X and Y across, Z up.
 * Every corner of every voxel holds one number, the distance to the surface in voxels (below zero is solid).
 * The ground starts flat at GroundCm above the base, or follows Heights; the Edits are then applied in order.
 * Only this description is saved: the numbers and the meshes are worked out again when the level opens, so a
 * level opens with its craters and mounds in place without a saved voxel file. The surface is meshed in chunks
 * (marching cubes), each with its own collision, and an edit rebuilds only the chunks it touches.
 */
UCLASS(BlueprintType)
class CLAWKUWORLD_API AClawkuVoxelGround : public AActor
{
	GENERATED_BODY()

public:
	AClawkuVoxelGround();

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Voxel")
	FIntVector Cells = FIntVector(32, 32, 16);

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Voxel", meta = (ClampMin = "1.0"))
	float VoxelCm = 50.0f;

	/** Height of the flat ground above the block's base, when Heights is empty. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Voxel")
	float GroundCm = 400.0f;

	/** Optional ground heights in cm above the base, (Cells.X + 1) * (Cells.Y + 1) values, rows along Y. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Voxel")
	TArray<float> Heights;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Voxel")
	TArray<FClawkuVoxelEdit> Edits;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "Voxel")
	TObjectPtr<UMaterialInterface> Material;

	/** Work the ground out again from its description (start shape, then Edits) and mesh all of it. */
	UFUNCTION(BlueprintCallable, CallInEditor, Category = "Voxel")
	void Rebuild();

	/** Take a ball of ground away, now. It is added to Edits, so it is still there after a rebuild. */
	UFUNCTION(BlueprintCallable, Category = "Voxel")
	void Dig(FVector WorldAt, float RadiusCm);

	/** Add a ball of ground, now. */
	UFUNCTION(BlueprintCallable, Category = "Voxel")
	void Fill(FVector WorldAt, float RadiusCm);

	UFUNCTION(BlueprintCallable, Category = "Voxel")
	void ApplyEdit(const FClawkuVoxelEdit& Edit);

	/** Voxel corners that are solid inside a world-space box. */
	UFUNCTION(BlueprintCallable, Category = "Voxel")
	int64 SolidCells(FVector WorldMin, FVector WorldMax) const;

	UFUNCTION(BlueprintCallable, Category = "Voxel")
	int32 TriangleCount() const;

	UFUNCTION(BlueprintCallable, Category = "Voxel")
	int32 ChunkCount() const { return Chunks.Num(); }

protected:
	virtual void OnConstruction(const FTransform& Transform) override;
	virtual void BeginPlay() override;

private:
	static constexpr int32 ChunkCells = 16;

	UPROPERTY(Transient)
	TArray<TObjectPtr<UDynamicMeshComponent>> Chunks;

	TArray<float> Field;
	FIntVector ChunkDims = FIntVector::ZeroValue;
	int32 Triangles = 0;

	int32 Index(int32 X, int32 Y, int32 Z) const { return (Z * (Cells.Y + 1) + Y) * (Cells.X + 1) + X; }
	void Generate();
	/** Changes the numbers; returns the corners it may have changed (inclusive). */
	FClawkuCorners Carve(const FClawkuVoxelEdit& Edit);
	void MeshChunk(const FIntVector& Chunk);
	void MeshTouched(const FClawkuCorners& Corners);
	double Sample(const FVector3d& P) const;
};
