#include "ClawkuWorldLibrary.h"

#include "Engine/Engine.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "NavMesh/RecastNavMesh.h"
#include "NavigationSystem.h"

int32 UClawkuWorldLibrary::BuildNavigation(UObject* WorldContextObject, float AgentRadiusCm, float AgentHeightCm, float MaxSlopeDeg, float MaxStepCm, float CellCm)
{
	UWorld* World = GEngine ? GEngine->GetWorldFromContextObject(WorldContextObject, EGetWorldErrorMode::ReturnNull) : nullptr;
	UNavigationSystemV1* Nav = World ? FNavigationSystem::GetCurrent<UNavigationSystemV1>(World) : nullptr;
	if (!Nav)
	{
		return -1;
	}
	for (TActorIterator<ARecastNavMesh> It(World); It; ++It)
	{
		ARecastNavMesh* Mesh = *It;
		Mesh->Modify();
		if (AgentRadiusCm > 0.0f) { Mesh->AgentRadius = AgentRadiusCm; }
		if (AgentHeightCm > 0.0f) { Mesh->AgentHeight = AgentHeightCm; }
		if (MaxSlopeDeg > 0.0f) { Mesh->AgentMaxSlope = MaxSlopeDeg; }
		for (uint8 R = 0; R < (uint8)ENavigationDataResolution::MAX; ++R)
		{
			const ENavigationDataResolution Resolution = (ENavigationDataResolution)R;
			if (CellCm > 0.0f)
			{
				Mesh->SetCellSize(Resolution, CellCm);
				Mesh->SetCellHeight(Resolution, CellCm);
			}
			if (MaxStepCm > 0.0f) { Mesh->SetAgentMaxStepHeight(Resolution, MaxStepCm); }
		}
	}
	// Outside a ticking editor the level's colliders may still be waiting to be taken in; do that first, or the bake
	// has nothing to stand on.
	// A level opened from a script keeps its 'still loading' lock until the editor ticks, which a build session never
	// does; the level is loaded by now, so the lock is released here.
	Nav->RemoveNavigationBuildLock(ENavigationBuildLock::AsyncLoadLock | ENavigationBuildLock::InitialLock, UNavigationSystemV1::ELockRemovalRebuildAction::NoRebuild);
	Nav->ProcessPendingOctreeUpdates();
	Nav->Tick(0.0f);
	Nav->Build();
	int32 Tiles = 0;
	for (TActorIterator<ARecastNavMesh> It(World); It; ++It)
	{
		Tiles += It->GetNumActiveTiles();
	}
	return Tiles;
}
