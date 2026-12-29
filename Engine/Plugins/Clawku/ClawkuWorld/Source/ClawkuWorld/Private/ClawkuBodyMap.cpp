#include "ClawkuBodyMap.h"

#include "Components/InstancedStaticMeshComponent.h"
#include "Components/SkeletalMeshComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "Engine/CollisionProfile.h"
#include "Engine/Engine.h"
#include "Engine/StaticMesh.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "GameFramework/Pawn.h"
#include "Materials/MaterialInterface.h"
#include "Misc/FileHelper.h"
#include "Physics/Experimental/PhysScene_Chaos.h"
#include "Policies/CondensedJsonPrintPolicy.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"
#include "StaticMeshResources.h"
#include "UObject/Package.h"
#include "UObject/UObjectIterator.h"
#if WITH_EDITOR
#include "StaticMeshCompiler.h"
#endif

namespace
{
	template <typename T> void Put(TArray64<uint8>& Out, const T& V) { Out.Append(reinterpret_cast<const uint8*>(&V), sizeof(T)); }

	FString LabelOf(const AActor* A)
	{
		if (!A) return FString();
#if WITH_EDITOR
		// GetActorLabel() would cache a missing label on the actor and broadcast a change.
		const FString& Label = A->GetActorLabel(false);
		if (!Label.IsEmpty()) return Label;
		FString Default = A->GetDefaultActorLabel();
		const FName Name = A->GetFName();
		if (!FActorSpawnUtils::IsGloballyUniqueName(Name) && Name.GetNumber() != NAME_NO_NUMBER_INTERNAL)
			Default.AppendInt(NAME_INTERNAL_TO_EXTERNAL(Name.GetNumber()));
		return Default;
#else
		return A->GetName();
#endif
	}

	bool SeenInGame(const UPrimitiveComponent* C)
	{
		return C->IsVisible() && !C->bHiddenInGame && !(C->GetOwner() && C->GetOwner()->IsHidden());
	}

	bool Answers(UWorld* W, const UStaticMeshComponent* S, const FCollisionQueryParams& Q)
	{
		FBox B = S->Bounds.GetBox();
		// The centre of a grove need not hit a tree.
		if (const UInstancedStaticMeshComponent* Im = Cast<UInstancedStaticMeshComponent>(S))
		{
			FTransform T;
			if (Im->GetInstanceTransform(0, T, true)) B = S->GetStaticMesh()->GetBoundingBox().TransformBy(T);
		}
		const FVector Centre = B.GetCenter(), E = B.GetExtent() + FVector(10.);
		TArray<FHitResult> Hits;
		for (const FVector& D : {FVector(0, 0, E.Z), FVector(E.X, 0, 0), FVector(0, E.Y, 0)})
		{
			// Ask for touches so a nearer blocker cannot hide this component. Only the hits, not the blocking flag, count.
			W->LineTraceMultiByChannel(Hits, Centre + D, Centre - D, ECC_Pawn, Q, FCollisionResponseParams(ECR_Overlap));
			for (const FHitResult& H : Hits) if (H.GetComponent() == S) return true;
		}
		return false;
	}

	void Prepare(UWorld* W, FPhysScene* Scene, const TSet<const AActor*>& Moving, const FCollisionQueryParams& Q, int32& Tried, int32& Answered)
	{
		// An editor script can run before the first tick, with bodies still queued or absent from scene queries.
		Scene->ProcessAsyncPhysicsStateJobs(true);
		Scene->ProcessDeferredCreatePhysicsState();
		struct FProbe { const UStaticMeshComponent* Mesh; double Nearest; };
		TArray<FProbe> Probes;
		for (TObjectIterator<UPrimitiveComponent> It; It; ++It)
		{
			UPrimitiveComponent* C = *It;
			if (!C->IsRegistered() || C->GetWorld() != W || !C->IsCollisionEnabled()) continue;
			if (!C->IsPhysicsStateCreated()) C->CreatePhysicsState(false);
			const UStaticMeshComponent* S = Cast<UStaticMeshComponent>(C);
			if (!S || !S->GetStaticMesh() || Moving.Contains(S->GetOwner()) || !SeenInGame(S)
				|| !S->IsQueryCollisionEnabled() || S->GetCollisionResponseToChannel(ECC_Pawn) != ECR_Block) continue;
			if (const UInstancedStaticMeshComponent* Im = Cast<UInstancedStaticMeshComponent>(S); Im && !Im->GetInstanceCount()) continue;
			Probes.Add({S, MAX_dbl});
		}
		Scene->Flush();

		// Probe far from previous samples so a dense cluster cannot take all 40 slots.
		int32 Pick = 0;
		while (!Probes.IsEmpty() && Tried < 40)
		{
			const UStaticMeshComponent* S = Probes[Pick].Mesh;
			Probes.RemoveAtSwap(Pick);
			++Tried;
			if (Answers(W, S, Q)) ++Answered;
			Pick = 0;
			for (int32 I = 0; I < Probes.Num(); ++I)
			{
				FProbe& P = Probes[I];
				P.Nearest = FMath::Min(P.Nearest, FVector::DistSquared(P.Mesh->Bounds.Origin, S->Bounds.Origin));
				if (P.Nearest > Probes[Pick].Nearest) Pick = I;
			}
		}
	}
}

FString UClawkuBodyMap::Survey(UObject* WorldContext, const FString& Base, const TArray<FVector>& Seeds, const TArray<FString>& SeedNames,
	const TArray<AActor*>& Movers, FClawkuBody Body, const float Cell, const float LowZ, const TArray<FBox2D>& Within, const int32 Most)
{
	UWorld* W = GEngine ? GEngine->GetWorldFromContextObject(WorldContext, EGetWorldErrorMode::ReturnNull) : nullptr;
	FPhysScene* Scene = W ? W->GetPhysicsScene() : nullptr;
	if (!Scene) return TEXT("NOT READY no physics scene");
	const float R = Body.RadiusCm, Half = Body.HeightCm * 0.5f, Step = Body.StepCm, Jump = FMath::Max(Step, Body.JumpCm);
	if (Cell <= 0.f || R <= 1.f || Half < R || Step < 0.f || Most < 0 || Base.IsEmpty()) return TEXT("NOT SAVED");
	const float FloorZ = FMath::Cos(FMath::DegreesToRadians(Body.FloorAngleDeg));
	const FCollisionShape Shape = FCollisionShape::MakeCapsule(R - 1.f, Half - 1.f);
	const ECollisionChannel Ch = Body.Channel;
	ECollisionChannel ProfileChannel;
	FCollisionResponseParams Resp;
	if (!UCollisionProfile::GetChannelAndResponseParams(Body.Profile, ProfileChannel, Resp)) return TEXT("NOT SAVED unknown collision profile");

#if WITH_EDITOR
	FStaticMeshCompilingManager::Get().FinishAllCompilation();
#endif
	TSet<const AActor*> Moving;
	for (AActor* A : Movers) if (IsValid(A)) Moving.Add(A);
	for (TActorIterator<APawn> It(W, APawn::StaticClass(), EActorIteratorFlags::SkipPendingKill); It; ++It) Moving.Add(*It);
	FCollisionQueryParams Q(SCENE_QUERY_STAT(ClawkuBodyMap), false);
	for (const AActor* A : Moving) Q.AddIgnoredActor(A);
	int32 Tried = 0, Answered = 0;
	Prepare(W, Scene, Moving, Q, Tried, Answered);
	if (Tried >= 5 && !Answered) return FString::Printf(TEXT("NOT READY tried=%d answered=0"), Tried);

	auto Inside = [&](const FIntPoint& K)
	{
		if (Within.IsEmpty()) return true;
		const FVector2D XY(K.X * Cell, K.Y * Cell);
		for (const FBox2D& B : Within) if (B.IsInsideOrOn(XY)) return true;
		return false;
	};

	TMap<const UPrimitiveComponent*, int32> Ids;
	TArray<const UPrimitiveComponent*> Comps;
	auto IdOf = [&](const UPrimitiveComponent* C) { if (!C) return -1; int32& I = Ids.FindOrAdd(C, -1); if (I < 0) { I = Comps.Num(); Comps.Add(C); } return I; };

	struct FNode { FVector3f At; int32 Seed; int32 Floor; float Out; };   // Out: cm walked since the last floor that is not a wide open one
	TArray<FNode> Nodes;
	TMap<FIntPoint, TArray<int32, TInlineAllocator<2>>> Seen;
	TArray64<uint8> Blocks;
	int32 NumBlocks = 0;
	auto Known = [&](const FIntPoint& K, const double Z) { if (const auto* L = Seen.Find(K)) for (int32 I : *L) if (FMath::Abs(Nodes[I].At.Z - Z) < 18.) return true; return false; };
	// With no bounds given, travel across an unbroken wide floor is limited, or a flat world would never end. Every place
	// left out for that reason is counted: the map is then not the whole level, and says so.
	const float Open = Within.IsEmpty() ? 2500.f : MAX_flt;
	int32 Cut = 0;
	auto Add = [&](const FIntPoint& K, const FVector& C, const int32 Seed, const UPrimitiveComponent* Floor, const float Before)
	{
		const bool bWide = Floor && FMath::Min(Floor->Bounds.BoxExtent.X, Floor->Bounds.BoxExtent.Y) > 7500.f;
		const float Out = bWide ? Before + Cell : 0.f;
		if (Out > Open) { ++Cut; return; }
		Seen.FindOrAdd(K).Add(Nodes.Num());
		Nodes.Add({FVector3f(C.X, C.Y, C.Z), Seed, IdOf(Floor), Out});
	};
	auto Sweep = [&](FHitResult& H, const FVector& A, const FVector& B) { return W->SweepSingleByChannel(H, A, B, FQuat::Identity, Ch, Shape, Q, Resp); };
	auto Land = [&](const FVector& From, const double Down, FVector& At, const UPrimitiveComponent*& Floor)
	{
		FHitResult H;
		if (!Sweep(H, From, From - FVector(0, 0, Down)) || H.bStartPenetrating) return false;
		if (H.ImpactNormal.Z < FloorZ)
		{
			FHitResult L;                                  // on an edge the floor right below counts, as the movement does it
			if (!W->LineTraceSingleByChannel(L, H.Location, H.Location - FVector(0, 0, Half + Step), Ch, Q, Resp) || L.ImpactNormal.Z < FloorZ) return false;
		}
		At = H.Location + FVector(0, 0, 2.);
		Floor = H.GetComponent();
		return At.Z - Half >= LowZ;
	};

	auto Seed = [&](const FVector& Near, const int32 I)
	{
		for (const float D : {0.f, 60.f, 110.f, 160.f}) for (int32 K = 0; K < (D > 0.f ? 8 : 1); ++K) for (const float Up : {10.f, 100.f})
		{
			FVector C = Near + FVector(FMath::Cos(K * UE_PI / 4), FMath::Sin(K * UE_PI / 4), 0) * D;
			const FIntPoint Key(FMath::RoundToInt(C.X / Cell), FMath::RoundToInt(C.Y / Cell));
			if (!Inside(Key)) continue;
			C = FVector(Key.X * Cell, Key.Y * Cell, Near.Z + Up);
			FVector At; const UPrimitiveComponent* F = nullptr;
			if (!Land(C, 400., At, F)) continue;
			if (!Known(Key, At.Z)) Add(Key, At, I, F, 0.f);
			return;
		}
	};
	int32 Next = 0;
	auto Spread = [&]()
	{
		for (; Next < Nodes.Num() && Nodes.Num() < Most; ++Next)
		{
			const FNode N = Nodes[Next];
			const FVector C(N.At);
			const FIntPoint K(FMath::RoundToInt(C.X / Cell), FMath::RoundToInt(C.Y / Cell));
			FHitResult H;
			const double Top = Sweep(H, C, C + FVector(0, 0, Jump)) ? FMath::Max(0., H.Location.Z - C.Z - 1.) : Jump;
			for (int32 D = 0; D < 4 && Nodes.Num() < Most; ++D)
			{
				const FIntPoint To = K + FIntPoint(D == 0 ? 1 : D == 1 ? -1 : 0, D == 2 ? 1 : D == 3 ? -1 : 0);
				if (!Inside(To)) continue;
				const FVector Side(To.X * Cell - C.X, To.Y * Cell - C.Y, 0);
				bool bThere = false;
				FHitResult First;
				for (const double Lift : {0., FMath::Min(Top, (double)Step), Top})   // straight on (under a low roof), a step up, a jump
				{
					const FVector A = C + FVector(0, 0, Lift);
					FHitResult X;
					if (Sweep(X, A, A + Side)) { if (Lift <= Step) First = X; continue; }
					FVector At; const UPrimitiveComponent* F = nullptr;
					bThere = true;                              // free that way (a drop too deep is not a wall)
					if (Land(A + Side, Lift + 600., At, F) && !Known(To, At.Z)) Add(To, At, N.Seed, F, N.Out);
					break;
				}
				if (!bThere)
				{
					Put(Blocks, Next); Put(Blocks, D); Put(Blocks, IdOf(First.GetComponent()));
					Put(Blocks, FVector3f(First.ImpactPoint));
					++NumBlocks;
				}
			}
		}
	};
	for (int32 I = 0; I < Seeds.Num() && Nodes.Num() < Most; ++I)
	{
		Seed(Seeds[I], I);
		Spread();
	}

	FBox Reach(ForceInit);
	for (const FNode& N : Nodes) Reach += FVector(N.At);
	Reach = Reach.ExpandBy(FVector(400., 400., 500.));
	const int32 Blockers = Comps.Num();
	for (TActorIterator<AActor> It(W); It; ++It)
	{
		TInlineComponentArray<UPrimitiveComponent*> L(*It);
		for (UPrimitiveComponent* C : L)
			if ((C->IsA<UStaticMeshComponent>() || C->IsA<USkeletalMeshComponent>()) && C->IsRegistered() && C->Bounds.GetBox().Intersect(Reach)) IdOf(C);
	}
	TArray64<uint8> Mesh, Xf;
	TMap<const UStaticMesh*, int32> MeshIds;
	TArray<TSharedPtr<FJsonValue>> JM, JC, JS;
	for (const UPrimitiveComponent* C : Comps)
	{
		TSharedPtr<FJsonObject> O = MakeShared<FJsonObject>();
		const AActor* A = C->GetOwner();
		const bool bSeen = SeenInGame(C);
		O->SetStringField(TEXT("actor"), LabelOf(A));
		O->SetStringField(TEXT("class"), A ? A->GetClass()->GetName() : FString());
		O->SetStringField(TEXT("comp"), C->GetName());
		O->SetStringField(TEXT("kind"), C->GetClass()->GetName());
		O->SetBoolField(TEXT("seen"), bSeen);
		O->SetBoolField(TEXT("solid"), C->IsQueryCollisionEnabled() && C->GetCollisionResponseToChannel(Ch) == ECR_Block);
		O->SetBoolField(TEXT("mover"), Moving.Contains(A));
		const FBox B = C->Bounds.GetBox();
		O->SetArrayField(TEXT("box"), {MakeShared<FJsonValueNumber>(B.Min.X), MakeShared<FJsonValueNumber>(B.Min.Y), MakeShared<FJsonValueNumber>(B.Min.Z),
		                               MakeShared<FJsonValueNumber>(B.Max.X), MakeShared<FJsonValueNumber>(B.Max.Y), MakeShared<FJsonValueNumber>(B.Max.Z)});
		TArray<TSharedPtr<FJsonValue>> Tags, Mats;
		if (A) for (const FName& T : A->Tags) Tags.Add(MakeShared<FJsonValueString>(T.ToString()));
		O->SetArrayField(TEXT("tags"), Tags);
		if (const UStaticMeshComponent* S = Cast<UStaticMeshComponent>(C); S && S->GetStaticMesh())
		{
			const UStaticMesh* SM = S->GetStaticMesh();
			O->SetStringField(TEXT("mesh"), SM->GetPathName());
			for (int32 I = 0; I < S->GetNumMaterials(); ++I)
				if (const UMaterialInterface* Mt = S->GetMaterial(I)) Mats.Add(MakeShared<FJsonValueString>(FString::Printf(TEXT("%s|%d"), *Mt->GetName(), (int32)Mt->GetBlendMode())));
				else Mats.Add(MakeShared<FJsonValueString>(TEXT("|0")));
			O->SetNumberField(TEXT("xf"), Xf.Num() / 64);
			int32 Num = 0;
			auto PutXf = [&](const FTransform& T) { const FMatrix44f X(T.ToMatrixWithScale()); Put(Xf, X); ++Num; };
			if (const UInstancedStaticMeshComponent* Im = Cast<UInstancedStaticMeshComponent>(S))
				for (int32 I = 0; I < Im->GetInstanceCount(); ++I) { FTransform T; if (Im->GetInstanceTransform(I, T, true)) PutXf(T); }
			else PutXf(S->GetComponentTransform());
			O->SetNumberField(TEXT("n"), Num);
			int32* Id = MeshIds.Find(SM);
			if (!Id)
			{
				TSharedPtr<FJsonObject> J = MakeShared<FJsonObject>();
				J->SetStringField(TEXT("path"), SM->GetPathName());
				J->SetNumberField(TEXT("at"), Mesh.Num());
				int32 Nv = 0, Nt = 0;
				const FStaticMeshRenderData* Rd = SM->GetRenderData();
				if (Rd && Rd->LODResources.Num())
				{
					const FStaticMeshLODResources& L = Rd->LODResources[0];
					const FPositionVertexBuffer& V = L.VertexBuffers.PositionVertexBuffer;
					const FIndexArrayView Ix = L.IndexBuffer.GetArrayView();
					if (V.GetVertexData() && Ix.Num())
					{
						Nv = V.GetNumVertices();
						for (int32 I = 0; I < Nv; ++I) Put(Mesh, V.VertexPosition(I));
						for (const FStaticMeshSection& Sec : L.Sections)
							for (uint32 I = Sec.FirstIndex; I + 2 < Sec.FirstIndex + Sec.NumTriangles * 3; I += 3, ++Nt)
								{ Put(Mesh, (int32)Ix[I]); Put(Mesh, (int32)Ix[I + 1]); Put(Mesh, (int32)Ix[I + 2]); Put(Mesh, (int32)Sec.MaterialIndex); }
					}
				}
				J->SetNumberField(TEXT("nv"), Nv);
				J->SetNumberField(TEXT("nt"), Nt);
				Id = &MeshIds.Add(SM, JM.Num());
				JM.Add(MakeShared<FJsonValueObject>(J));
			}
			O->SetNumberField(TEXT("m"), *Id);
		}
		O->SetArrayField(TEXT("mats"), Mats);
		JC.Add(MakeShared<FJsonValueObject>(O));
	}
	for (int32 I = 0; I < Seeds.Num(); ++I) JS.Add(MakeShared<FJsonValueString>(SeedNames.IsValidIndex(I) ? SeedNames[I] : FString()));
	TArray64<uint8> Nb;
	Nb.Reserve(int64(Nodes.Num()) * 20);
	for (const FNode& N : Nodes) { Put(Nb, N.At - FVector3f(0, 0, Half + 2.f)); Put(Nb, N.Seed); Put(Nb, N.Floor); }
	TSharedRef<FJsonObject> J = MakeShared<FJsonObject>();
	J->SetStringField(TEXT("schema"), TEXT("clawku-body-map/1"));
	J->SetStringField(TEXT("level"), W->GetOutermost()->GetName());
	J->SetNumberField(TEXT("cell"), Cell); J->SetNumberField(TEXT("radius"), R); J->SetNumberField(TEXT("height"), Half * 2.f);
	J->SetNumberField(TEXT("step"), Step); J->SetNumberField(TEXT("jump"), Jump);
	J->SetNumberField(TEXT("nodes"), Nodes.Num()); J->SetNumberField(TEXT("blocks"), NumBlocks); J->SetNumberField(TEXT("blockers"), Blockers);
	TSharedRef<FJsonObject> Ready = MakeShared<FJsonObject>();
	Ready->SetNumberField(TEXT("tried"), Tried); Ready->SetNumberField(TEXT("answered"), Answered);
	J->SetObjectField(TEXT("ready"), Ready);
	J->SetNumberField(TEXT("cut"), Cut);
	J->SetBoolField(TEXT("full"), Nodes.Num() < Most && !Cut);
	J->SetArrayField(TEXT("seeds"), JS); J->SetArrayField(TEXT("meshes"), JM); J->SetArrayField(TEXT("comps"), JC);
	FString Text;
	FJsonSerializer::Serialize(J, TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Text));
	const bool bOk = FFileHelper::SaveStringToFile(Text, *(Base + TEXT(".json")), FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM)
		&& FFileHelper::SaveArrayToFile(Nb, *(Base + TEXT(".nodes"))) && FFileHelper::SaveArrayToFile(Blocks, *(Base + TEXT(".blocks")))
		&& FFileHelper::SaveArrayToFile(Mesh, *(Base + TEXT(".mesh"))) && FFileHelper::SaveArrayToFile(Xf, *(Base + TEXT(".xf")));
	return FString::Printf(TEXT("%s places=%d stops=%d seeds=%d parts=%d models=%d jump=%.0f %s"), bOk ? TEXT("saved") : TEXT("NOT SAVED"),
	                       Nodes.Num(), NumBlocks, Seeds.Num(), Comps.Num(), JM.Num(), Jump, *Base);
}
