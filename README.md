# Mob Fort <img align="right" width=128, height=128 src="https://github.com/Vaei/MobFort/blob/main/Resources/Icon128.png">

Stylized unlit master materials for characters, weapons and environments, shaded the way Riot describes Valorant and Valve describes Team Fortress 2. You set the lighting with gradients and a reflection panorama, and a character reads the same in any room. The masters ship built and need no generate step.

UE5.8+. Requires [GradientTool](https://github.com/Vaei/GradientTool).

<!-- TODO(image): hero shot - one character unchanged across three very different rooms -->

## Setup

```
cd YourProject/Plugins
git clone git@github.com:Vaei/GradientTool.git
git clone git@github.com:Vaei/MobFort.git
```

1. Build and open the project. A **Fort** button appears on the level editor toolbar.
2. Point `SpecPanorama` at an equirectangular HDR that matches the level's sky. It needs mips, so set its mip generation to anything but `NoMipmaps`.
3. Click **Fort > Sync Sun From Directional Light**. Run it again whenever the sun moves, or install [ForwardRender](https://github.com/Vaei/ForwardRender), which keeps the sun in sync while you edit.
4. Make an instance of `M_FortCharacter`, set `BaseColor`, `Normal` and `CRM`, and tick `bUseCRMTexture`.
5. Duplicate the instance and tick `bEnemy` for the second rim colour.

For a MetaHuman, skip step 4. Select its Blueprint in the Content Browser and click **Fort > MetaHuman To Fort**. You don't need the MetaHuman plugin enabled.

Check it with **Fort > Verify Contract**, which writes its results to the Output Log. On a cold derived data cache, run it twice.

## Troubleshooting

**Everything is flat grey.** `SpecPanorama` is still the 4x4 placeholder. Assign a real panorama.

**Everything is blown out white.** `SpecularScalar` is too high for a bright HDR. It defaults to 0.12, so go lower before going higher.

**Rough surfaces look like mirrors.** The panorama has no mips.

**Rotating the sun doesn't change how a character is lit.** The masters are unlit, so they never see a light. Run **Fort > Sync Sun From Directional Light**.

**Everyone is pink.** `SkinAmount` is above 0 on a mesh with no vertex paint. Paint skin red, or leave `SkinAmount` at 0.

**Enemies have the ally rim.** `bEnemy` is a static switch, and can't be set at runtime. Use a second instance.

More on the [troubleshooting page](https://vaei.github.io/MobFort/troubleshooting.html), including the MetaHuman conversion.

## Documentation

**[vaei.github.io/MobFort](https://vaei.github.io/MobFort/)**, or open [`docs/index.html`](docs/index.html) from a clone. It works straight off disk.

| | |
|---|---|
| [Install](https://vaei.github.io/MobFort/install.html) | Plugin, panorama, sun, your first character |
| [Masters](https://vaei.github.io/MobFort/masters.html) | Parameters on all three |
| [Gradients](https://vaei.github.io/MobFort/gradients.html) | The atlas, and one per character |
| [Lighting](https://vaei.github.io/MobFort/lighting.html) | The sun, indirect, distance |
| [Cost](https://vaei.github.io/MobFort/performance.html) | What each switch gives back, measured |
| [Troubleshooting](https://vaei.github.io/MobFort/troubleshooting.html) | Symptom to cause |

The shading is in [`MobFortShading.ush`](Shaders/Public/MobFortShading.ush). To add your own material functions to the masters, name them in **Project Settings > Mob Fort** at `Surface`, `Output` or `WorldPositionOffset`. **Fort > Rebuild Materials** wires them in.

## Related

- [Valorant shaders and gameplay clarity](https://technology.riotgames.com/news/valorant-shaders-and-gameplay-clarity): the gradient lambert, panoramic specular, rim biases and fake skin these masters implement.
- [Illustrative rendering in Team Fortress 2](https://steamcdn-a.akamaihd.net/apps/valve/2007/NPAR07_IllustrativeRenderingInTeamFortress2.pdf): where the wrapped falloff and the rim light come from.
- [Mobile forward rendering guide](https://blog.daftsoftware.com/unreal-perf-maxing/), with a starter project.
- [MobMaterials](https://github.com/Vaei/MobMaterials): lit landscape, surface and foliage masters for the world around the characters.
- [MobLights](https://github.com/Vaei/MobLights): local lights and fog for the same renderer.
- [MobWater](https://github.com/Vaei/MobWater): ponds, lakes, rivers and ocean.
- [MobWorld](https://github.com/Vaei/MobWorld): keeps the sun, sky and wetness on these masters in sync at runtime.

## License

MIT. Documentation ships IBM Plex under the SIL Open Font License 1.1, see `docs/assets/fonts/OFL.txt`.
