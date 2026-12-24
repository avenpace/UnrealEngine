using System.IO;
using UnrealBuildTool;

public class ClawkuJolt : ModuleRules
{
	public ClawkuJolt(ReadOnlyTargetRules Target) : base(Target)
	{
		// Jolt Physics (MIT, Private/ThirdParty/Jolt) is compiled into this module as it is: one file at a time, without
		// the engine's shared headers in front of it.
		PCHUsage = PCHUsageMode.NoPCHs;
		bUseUnity = false;
		PrivateIncludePaths.Add(Path.Combine(ModuleDirectory, "Private", "ThirdParty"));
		CppCompileWarningSettings.UndefinedIdentifierWarningLevel = WarningLevel.Off;
		CppCompileWarningSettings.UnreachableCodeWarningLevel = WarningLevel.Off;
		CppCompileWarningSettings.ShadowVariableWarningLevel = WarningLevel.Off;
		PublicDependencyModuleNames.AddRange(new string[] { "Core", "CoreUObject", "Engine" });
		PrivateDependencyModuleNames.AddRange(new string[] { "Landscape", "GeometryCore", "GeometryFramework", "PhysicsCore" });
	}
}
