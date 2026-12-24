#include "ClawkuVoxelGround.h"

#include "Components/DynamicMeshComponent.h"
#include "Components/SceneComponent.h"
#include "DynamicMesh/DynamicMesh3.h"
#include "DynamicMesh/MeshNormals.h"
#include "Generators/MarchingCubes.h"
#include "Materials/MaterialInterface.h"

using namespace UE::Geometry;

AClawkuVoxelGround::AClawkuVoxelGround()
{
	PrimaryActorTick.bCanEverTick = false;
	RootComponent = CreateDefaultSubobject<USceneComponent>(TEXT("Root"));
}

void AClawkuVoxelGround::OnConstruction(const FTransform& Transform)
{
	Super::OnConstruction(Transform);
	Rebuild();
}

void AClawkuVoxelGround::BeginPlay()
{
	Super::BeginPlay();
	if (Chunks.Num() == 0)
	{
		Rebuild();
	}
}

void AClawkuVoxelGround::Generate()
{
	Cells.X = FMath::Clamp(Cells.X, 1, 1024);
	Cells.Y = FMath::Clamp(Cells.Y, 1, 1024);
	Cells.Z = FMath::Clamp(Cells.Z, 1, 1024);
	VoxelCm = FMath::Max(VoxelCm, 1.0f);
	Field.SetNumUninitialized((Cells.X + 1) * (Cells.Y + 1) * (Cells.Z + 1));
	const bool bHeights = Heights.Num() == (Cells.X + 1) * (Cells.Y + 1);
	for (int32 Z = 0; Z <= Cells.Z; ++Z)
	{
		for (int32 Y = 0; Y <= Cells.Y; ++Y)
		{
			for (int32 X = 0; X <= Cells.X; ++X)
			{
				const float Ground = (bHeights ? Heights[Y * (Cells.X + 1) + X] : GroundCm) / VoxelCm;
				Field[Index(X, Y, Z)] = float(Z) - Ground;
			}
		}
	}
}

FClawkuCorners AClawkuVoxelGround::Carve(const FClawkuVoxelEdit& Edit)
{
	FClawkuCorners Out;
	if (Field.Num() == 0)
	{
		return Out;
	}
	// The edit in the block's own space, in voxels.
	const FVector Local = GetActorTransform().InverseTransformPosition(Edit.At) / VoxelCm;
	const FVector Half = (Edit.bBox ? Edit.Size * 0.5 : FVector(Edit.Size.X)) / VoxelCm;
	const FIntVector Lo(FMath::Max(0, FMath::FloorToInt32(Local.X - Half.X) - 2), FMath::Max(0, FMath::FloorToInt32(Local.Y - Half.Y) - 2), FMath::Max(0, FMath::FloorToInt32(Local.Z - Half.Z) - 2));
	const FIntVector Hi(FMath::Min(Cells.X, FMath::CeilToInt32(Local.X + Half.X) + 2), FMath::Min(Cells.Y, FMath::CeilToInt32(Local.Y + Half.Y) + 2), FMath::Min(Cells.Z, FMath::CeilToInt32(Local.Z + Half.Z) + 2));
	for (int32 Z = Lo.Z; Z <= Hi.Z; ++Z)
	{
		for (int32 Y = Lo.Y; Y <= Hi.Y; ++Y)
		{
			for (int32 X = Lo.X; X <= Hi.X; ++X)
			{
				const FVector D = FVector(X, Y, Z) - Local;
				double Shape; // distance to the edit's surface, below zero inside it
				if (Edit.bBox)
				{
					const FVector Q(FMath::Abs(D.X) - Half.X, FMath::Abs(D.Y) - Half.Y, FMath::Abs(D.Z) - Half.Z);
					Shape = FVector(FMath::Max(Q.X, 0.0), FMath::Max(Q.Y, 0.0), FMath::Max(Q.Z, 0.0)).Size() + FMath::Min(Q.GetMax(), 0.0);
				}
				else
				{
					Shape = D.Size() - Half.X;
				}
				float& V = Field[Index(X, Y, Z)];
				V = Edit.bFill ? FMath::Min(V, float(Shape)) : FMath::Max(V, float(-Shape));
			}
		}
	}
	Out.Min = Lo;
	Out.Max = Hi;
	return Out;
}

double AClawkuVoxelGround::Sample(const FVector3d& P) const
{
	// Outside the block is open air, far from any surface: the ground then gets its sides and its underside right at
	// the block's faces.
	if (P.X < -1e-6 || P.Y < -1e-6 || P.Z < -1e-6 || P.X > Cells.X + 1e-6 || P.Y > Cells.Y + 1e-6 || P.Z > Cells.Z + 1e-6)
	{
		return 1000.0;
	}
	const double X = FMath::Clamp(P.X, 0.0, double(Cells.X));
	const double Y = FMath::Clamp(P.Y, 0.0, double(Cells.Y));
	const double Z = FMath::Clamp(P.Z, 0.0, double(Cells.Z));
	const int32 X0 = FMath::Min(int32(X), Cells.X - 1);
	const int32 Y0 = FMath::Min(int32(Y), Cells.Y - 1);
	const int32 Z0 = FMath::Min(int32(Z), Cells.Z - 1);
	const double Fx = X - X0, Fy = Y - Y0, Fz = Z - Z0;
	auto At = [this](int32 A, int32 B, int32 C) { return double(Field[Index(A, B, C)]); };
	const double C00 = FMath::Lerp(At(X0, Y0, Z0), At(X0 + 1, Y0, Z0), Fx);
	const double C10 = FMath::Lerp(At(X0, Y0 + 1, Z0), At(X0 + 1, Y0 + 1, Z0), Fx);
	const double C01 = FMath::Lerp(At(X0, Y0, Z0 + 1), At(X0 + 1, Y0, Z0 + 1), Fx);
	const double C11 = FMath::Lerp(At(X0, Y0 + 1, Z0 + 1), At(X0 + 1, Y0 + 1, Z0 + 1), Fx);
	return FMath::Lerp(FMath::Lerp(C00, C10, Fy), FMath::Lerp(C01, C11, Fy), Fz);
}

void AClawkuVoxelGround::MeshChunk(const FIntVector& Chunk)
{
	const int32 Slot = (Chunk.Z * ChunkDims.Y + Chunk.Y) * ChunkDims.X + Chunk.X;
	if (!Chunks.IsValidIndex(Slot) || !Chunks[Slot])
	{
		return;
	}
	// A chunk on the block's edge also meshes the one cell beyond it, where the ground's side or underside lies.
	const FVector3d Lo(Chunk.X * ChunkCells - (Chunk.X == 0), Chunk.Y * ChunkCells - (Chunk.Y == 0), Chunk.Z * ChunkCells - (Chunk.Z == 0));
	const FVector3d Hi(FMath::Min((Chunk.X + 1) * ChunkCells, Cells.X) + (Chunk.X == ChunkDims.X - 1), FMath::Min((Chunk.Y + 1) * ChunkCells, Cells.Y) + (Chunk.Y == ChunkDims.Y - 1),
		FMath::Min((Chunk.Z + 1) * ChunkCells, Cells.Z) + (Chunk.Z == ChunkDims.Z - 1));
	FMarchingCubes Cubes;
	Cubes.Implicit = [this](FVector3d P) { return Sample(P); };
	Cubes.IsoValue = 0.0;
	Cubes.CubeSize = 1.0;
	// The mesher fills whole cells from the low corner and may spill one cell over; the top corner is pulled in a little.
	Cubes.Bounds = FAxisAlignedBox3d(Lo, Hi - FVector3d(0.001));
	Cubes.bParallelCompute = false;
	Cubes.RootMode = ERootfindingModes::SingleLerp;
	FDynamicMesh3 Mesh(&Cubes.Generate());
	Mesh.ReverseOrientation(false); // the mesher winds its triangles to face the solid side; the engine draws and traces the other
	const double Scale = VoxelCm;
	for (int32 Vid : Mesh.VertexIndicesItr())
	{
		Mesh.SetVertex(Vid, Mesh.GetVertex(Vid) * Scale);
	}
	Mesh.EnableVertexNormals(FVector3f::UpVector);
	FMeshNormals::QuickComputeVertexNormals(Mesh);
	UDynamicMeshComponent* Component = Chunks[Slot];
	Triangles += Mesh.TriangleCount() - Component->GetMesh()->TriangleCount();
	Component->SetMesh(MoveTemp(Mesh));
	Component->NotifyMeshUpdated();
	Component->UpdateCollision(false);
}

void AClawkuVoxelGround::MeshTouched(const FClawkuCorners& Corners)
{
	if (Corners.Max.X < Corners.Min.X || ChunkDims.X == 0)
	{
		return;
	}
	// A corner on a chunk's edge belongs to the chunks on both sides of it.
	const FIntVector Lo(FMath::Max(0, (Corners.Min.X - 1) / ChunkCells), FMath::Max(0, (Corners.Min.Y - 1) / ChunkCells), FMath::Max(0, (Corners.Min.Z - 1) / ChunkCells));
	const FIntVector Hi(FMath::Min(ChunkDims.X - 1, Corners.Max.X / ChunkCells), FMath::Min(ChunkDims.Y - 1, Corners.Max.Y / ChunkCells), FMath::Min(ChunkDims.Z - 1, Corners.Max.Z / ChunkCells));
	for (int32 Z = Lo.Z; Z <= Hi.Z; ++Z)
	{
		for (int32 Y = Lo.Y; Y <= Hi.Y; ++Y)
		{
			for (int32 X = Lo.X; X <= Hi.X; ++X)
			{
				MeshChunk(FIntVector(X, Y, Z));
			}
		}
	}
}

void AClawkuVoxelGround::Rebuild()
{
	for (UDynamicMeshComponent* Old : Chunks)
	{
		if (Old)
		{
			Old->DestroyComponent();
		}
	}
	Chunks.Reset();
	Triangles = 0;
	Generate();
	for (const FClawkuVoxelEdit& Edit : Edits)
	{
		Carve(Edit);
	}
	ChunkDims = FIntVector(FMath::DivideAndRoundUp(Cells.X, ChunkCells), FMath::DivideAndRoundUp(Cells.Y, ChunkCells), FMath::DivideAndRoundUp(Cells.Z, ChunkCells));
	Chunks.SetNum(ChunkDims.X * ChunkDims.Y * ChunkDims.Z);
	for (int32 Z = 0; Z < ChunkDims.Z; ++Z)
	{
		for (int32 Y = 0; Y < ChunkDims.Y; ++Y)
		{
			for (int32 X = 0; X < ChunkDims.X; ++X)
			{
				UDynamicMeshComponent* Component = NewObject<UDynamicMeshComponent>(this, NAME_None, RF_Transient);
				Component->SetupAttachment(RootComponent);
				Component->SetMobility(EComponentMobility::Movable);
				Component->EnableComplexAsSimpleCollision();
				Component->SetCollisionProfileName(TEXT("BlockAll"));
				Component->SetDeferredCollisionUpdatesEnabled(true, false);
				Component->SetMaterial(0, Material);
				Component->RegisterComponent();
				Chunks[(Z * ChunkDims.Y + Y) * ChunkDims.X + X] = Component;
				MeshChunk(FIntVector(X, Y, Z));
			}
		}
	}
}

void AClawkuVoxelGround::ApplyEdit(const FClawkuVoxelEdit& Edit)
{
	Edits.Add(Edit);
	if (Field.Num() == 0)
	{
		Rebuild();
		return;
	}
	MeshTouched(Carve(Edit));
}

void AClawkuVoxelGround::Dig(FVector WorldAt, float RadiusCm)
{
	FClawkuVoxelEdit Edit;
	Edit.At = WorldAt;
	Edit.Size = FVector(RadiusCm);
	ApplyEdit(Edit);
}

void AClawkuVoxelGround::Fill(FVector WorldAt, float RadiusCm)
{
	FClawkuVoxelEdit Edit;
	Edit.bFill = true;
	Edit.At = WorldAt;
	Edit.Size = FVector(RadiusCm);
	ApplyEdit(Edit);
}

int64 AClawkuVoxelGround::SolidCells(FVector WorldMin, FVector WorldMax) const
{
	if (Field.Num() == 0)
	{
		return -1;
	}
	const FTransform ToLocal = GetActorTransform().Inverse();
	const FBox Local = FBox(WorldMin, WorldMax).TransformBy(ToLocal);
	const FIntVector Lo(FMath::Max(0, FMath::CeilToInt32(Local.Min.X / VoxelCm - 1e-4)), FMath::Max(0, FMath::CeilToInt32(Local.Min.Y / VoxelCm - 1e-4)), FMath::Max(0, FMath::CeilToInt32(Local.Min.Z / VoxelCm - 1e-4)));
	const FIntVector Hi(FMath::Min(Cells.X, FMath::FloorToInt32(Local.Max.X / VoxelCm + 1e-4)), FMath::Min(Cells.Y, FMath::FloorToInt32(Local.Max.Y / VoxelCm + 1e-4)), FMath::Min(Cells.Z, FMath::FloorToInt32(Local.Max.Z / VoxelCm + 1e-4)));
	int64 Solid = 0;
	for (int32 Z = Lo.Z; Z <= Hi.Z; ++Z)
	{
		for (int32 Y = Lo.Y; Y <= Hi.Y; ++Y)
		{
			for (int32 X = Lo.X; X <= Hi.X; ++X)
			{
				Solid += Field[Index(X, Y, Z)] < 0.0f ? 1 : 0;
			}
		}
	}
	return Solid;
}

int32 AClawkuVoxelGround::TriangleCount() const
{
	return Triangles;
}
