// Copyright (c) Jared Taylor

#pragma once

#include "CoreMinimal.h"
#include "Engine/DeveloperSettings.h"
#include "Materials/MaterialFunction.h"
#include "MobFortHooks.generated.h"

/**
 * Where in a generated master a project's own material function is spliced in.
 *
 * The masters are generated, so anything hand-wired into one is lost the next time they are
 * authored. A hook is how a project keeps its own maths in a generated material: name a function,
 * name a point, and the generator wires it in every time.
 *
 * A hook function is wired by name. Every input it declares is looked up in the signals live at
 * that point and connected if one matches; an input naming nothing available is left on its own
 * default. Every output it declares replaces the signal of the same name, and a signal the
 * function has no output for passes through untouched. Generating logs the pool at each point.
 */
UENUM(BlueprintType)
enum class EMobFortHookPoint : uint8
{
	/**
	 * After MF_FortSurface has read the maps, before any of it is composed into a colour.
	 *
	 * The surface as the art authored it: Albedo, N, Roughness, Metallic, Cavity, Specular,
	 * Emissive, Wet, and the scales the lighting is about to be weighed by. Where a project's own
	 * layer, mask or wear belongs, since the whole response is then computed from what it leaves.
	 */
	Surface,

	/**
	 * After MF_FortCompose, with nothing after it but the emissive pin.
	 *
	 * Colour, plus everything Surface carried. These masters are unlit and put the whole response
	 * on emissive, so this is the point for anything that grades or replaces the finished look.
	 */
	Output,

	/**
	 * Added to world position offset, which these masters do not otherwise drive.
	 *
	 * Declare an output named WorldPositionOffset. Nothing else here is replaceable.
	 */
	WorldPositionOffset,
};

/** One project material function, and where it goes. */
USTRUCT(BlueprintType)
struct MOBFORT_API FMobFortHook
{
	GENERATED_BODY()

	/**
	 * The function to splice in. Its inputs and outputs are matched to the master's signals by name.
	 *
	 * A material function, not an instance of one: the generator reads the declared pin names off
	 * the asset's own graph.
	 */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Config, Category="Hook")
	TSoftObjectPtr<UMaterialFunction> Function;

	/** Where in the master it goes. Which signals it can read and replace follows from this. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Config, Category="Hook")
	EMobFortHookPoint Point = EMobFortHookPoint::Output;

	/**
	 * Static bool parameter gating the whole hook. Leave empty and it is always in.
	 *
	 * Worth naming for anything most instances do not want: a static switch takes its dead branch
	 * with it, so an instance with the switch off compiles none of the function.
	 */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Config, Category="Hook")
	FName SwitchName = NAME_None;

	/** What that switch defaults to on the master. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Config, Category="Hook")
	bool bSwitchDefault = false;

	/** Parameter group the switch is filed under in an instance. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Config, Category="Hook")
	FName SwitchGroup = TEXT("Project");

	/**
	 * Which masters it goes into. Empty is all three.
	 *
	 * The three differ in what they are for rather than in how they shade, so a hook usually wants
	 * all of them. Naming one is for the case it does not: a rim that suits a character reads as a
	 * mistake on a crate.
	 */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Config, Category="Hook")
	TArray<FName> Masters;
};

/**
 * Project material functions spliced into the masters as they are generated.
 *
 * The point of them is that a generated material cannot be hand-edited and keep the edit: the next
 * authoring run empties the graph and rebuilds it. Put the project's own maths in a function, name
 * it here, and every regenerate wires it back in.
 */
UCLASS(Config=Engine, DefaultConfig, BlueprintType, meta=(DisplayName="Mob Fort"))
class MOBFORT_API UMobFortSettings : public UDeveloperSettings
{
	GENERATED_BODY()

public:
	/** Functions spliced into M_FortBase, M_FortCharacter and M_FortWeapon as they are authored. */
	UPROPERTY(EditAnywhere, Config, Category="Hooks")
	TArray<FMobFortHook> Hooks;
};
