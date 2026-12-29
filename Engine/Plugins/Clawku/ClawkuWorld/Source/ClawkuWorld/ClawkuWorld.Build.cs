using UnrealBuildTool;

public class ClawkuWorld : ModuleRules
{
	public ClawkuWorld(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
		PublicDependencyModuleNames.AddRange(new string[] { "Core", "CoreUObject", "Engine" });
		PrivateDependencyModuleNames.AddRange(new string[] { "GeometryCore", "GeometryFramework", "DynamicMesh", "NavigationSystem", "Json", "PhysicsCore" });
	}
}
