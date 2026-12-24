#include "ClawkuJoltBodyComponent.h"

#include "ClawkuJoltSubsystem.h"
#include "ClawkuJoltWorld.h"
#include "Engine/World.h"
#include "GameFramework/Actor.h"

namespace
{
	FClawkuJoltWorld* JoltOf(const UActorComponent* Component)
	{
		const UWorld* World = Component->GetWorld();
		const UClawkuJoltSubsystem* Subsystem = World ? World->GetSubsystem<UClawkuJoltSubsystem>() : nullptr;
		return Subsystem ? Subsystem->GetJolt() : nullptr;
	}
}

UClawkuJoltBodyComponent* UClawkuJoltBodyComponent::AddTo(AActor* Actor)
{
	if (!Actor)
	{
		return nullptr;
	}
	if (UClawkuJoltBodyComponent* Has = Actor->FindComponentByClass<UClawkuJoltBodyComponent>())
	{
		return Has;
	}
	UClawkuJoltBodyComponent* Body = NewObject<UClawkuJoltBodyComponent>(Actor, TEXT("JoltBody"), RF_Transactional);
	Actor->AddInstanceComponent(Body);
	Body->RegisterComponent();
	Actor->Modify();
	return Body;
}

void UClawkuJoltBodyComponent::BeginPlay()
{
	Super::BeginPlay();
	if (UClawkuJoltSubsystem* Subsystem = GetWorld() ? GetWorld()->GetSubsystem<UClawkuJoltSubsystem>() : nullptr)
	{
		Subsystem->Register(this);
	}
}

void UClawkuJoltBodyComponent::EndPlay(const EEndPlayReason::Type Reason)
{
	if (UClawkuJoltSubsystem* Subsystem = GetWorld() ? GetWorld()->GetSubsystem<UClawkuJoltSubsystem>() : nullptr)
	{
		Subsystem->Unregister(this);
	}
	Body = 0;
	Super::EndPlay(Reason);
}

FVector UClawkuJoltBodyComponent::GetVelocity() const
{
	FClawkuJoltWorld* Jolt = JoltOf(this);
	return Jolt && Body ? Jolt->VelocityCm(Body) : FVector::ZeroVector;
}

void UClawkuJoltBodyComponent::SetVelocity(FVector Velocity)
{
	if (FClawkuJoltWorld* Jolt = JoltOf(this))
	{
		Jolt->SetVelocityCm(Body, Velocity);
	}
}

void UClawkuJoltBodyComponent::AddImpulse(FVector Impulse)
{
	if (FClawkuJoltWorld* Jolt = JoltOf(this))
	{
		Jolt->AddImpulse(Body, Impulse);
	}
}

bool UClawkuJoltBodyComponent::IsAsleep() const
{
	FClawkuJoltWorld* Jolt = JoltOf(this);
	return !(Jolt && Body && Jolt->IsActive(Body));
}
