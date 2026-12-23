"""Puts an assembled MetaHuman on M_FortCharacter.

    Fort -> Convert MetaHuman, with the character's Blueprint or its skeletal meshes selected in
    the content browser.

or by hand:

    import fort_metahuman
    fort_metahuman.convert_selected()
    fort_metahuman.convert('/Game/MetaHumans/Name/Face/SKM_Name_FaceMesh')
    fort_metahuman.restore('/Game/MetaHumans/Name/Face/SKM_Name_FaceMesh')

Everything is read off the assets by name: slot names, parameter names, texture settings. Nothing
here imports or loads a MetaHuman module, so the plugin does not depend on one and a project that
only holds the assembled assets converts the same as one with the creator enabled.

One Fort instance is made per source material, in a Fort folder beside the mesh, and the mesh's
slots are pointed at them. Each instance remembers the material it replaced, so converting twice
rebuilds from the original rather than from its own output, and restore() puts the originals back.

What a slot becomes is decided by its name first and by its material second:

    head_*, body_*          skin: the baked base colour and normal, skin falloff and underglow on
    eyeLeft_*, eyeRight_*   one texture baked from the sclera and the iris, which a MetaHuman keeps
                            apart and composites in a shader these masters do not have
    teeth_*                 the baked base colour and normal
    eyeshell, eyeEdge,      hidden. They are translucent overlays for a lit eye, and the masters
    eyelashes, saliva,      are opaque
    cartilage
    anything else           clothing: whatever base colour and normal the material names, or its
                            colour as a tint when it has no base colour texture

Roughness is a constant per kind rather than the MetaHuman's own map. Its packed map is specular,
roughness, metallic and the masters read cavity, roughness, metallic, so assigning it would darken
the albedo by the specular channel.

Hair is taken from the card meshes a groom already carries, not from its strands. Each groom on a
converted Blueprint has its cards static mesh pointed at an M_FortHair instance: the groom's own
coverage texture as the mask, and its melanin as a flat colour. The groom itself is not touched. The
static mesh is modelled where it sits on the body's reference pose, so it is used by attaching it to
the head bone with the inverse of that bone's reference transform. It does not move with the face
or swing.
"""

import math
import re

import unreal

import fort_version

MEL = unreal.MaterialEditingLibrary
EAL = unreal.EditorAssetLibrary
KRL = unreal.RenderingLibrary

CHARACTER_MASTER = '/MobFort/M_FortCharacter'
HAIR_MASTER = '/MobFort/M_FortHair'
HIDE_MATERIAL = '/MobFort/Tools/M_FortHide'
EYE_BAKE_MATERIAL = '/MobFort/Tools/M_FortEyeBake'
WHITE = '/MobFort/Textures/T_BaseWhite'

OUTPUT_SUBFOLDER = 'Fort'
INSTANCE_PREFIX = 'MI_Fort_'
TEXTURE_PREFIX = 'T_Fort_'

# The material an instance replaced, kept on the instance so a second run and restore() can find it.
SOURCE_TAG = 'MobFortSource'

SKIN, EYE, TEETH, SURFACE, HIDE = 'skin', 'eye', 'teeth', 'surface', 'hide'

# Slot name prefixes, lower case. A MetaHuman's slots are named for the mesh they came from.
SLOT_KINDS = [
    ('head_', SKIN),
    ('body_', SKIN),
    ('eyeleft_', EYE),
    ('eyeright_', EYE),
    ('teeth_', TEETH),
    ('eyeshell_', HIDE),
    ('eyeedge_', HIDE),
    ('eyelashes_', HIDE),
    ('saliva_', HIDE),
    ('cartilage_', HIDE),
]

# Parameter names in the order they are trusted, lower case. Baked names come first because a baked
# material still carries the unbaked parameters, sitting on flat placeholders.
BASE_COLOR_NAMES = ['basecolor baked', 'basecolor', 'basecolor original', 'base color',
                    'basecolortexture', 'diffuse', 'albedo']
NORMAL_NAMES = ['normal baked', 'normal', 'normal original', 'normalmap', 'normaltexture']
SCLERA_NAMES = ['sclera basecolor baked', 'sclera basecolor']
SCLERA_NORMAL_NAMES = ['sclera normal baked', 'sclera normal']
IRIS_NAMES = ['iris basecolor baked', 'iris']
TINT_NAMES = ['diffuse_color_1', 'basecolor', 'base color', 'color', 'tint']

ROUGHNESS = {SKIN: 0.55, EYE: 0.1, TEETH: 0.3, SURFACE: 0.8}

# The eye shader's own names for where the iris sits and how far it lifts the iris texture, which
# is authored dark because that shader brightens it.
IRIS_RADIUS_PARAM = 'Cornea Size'
IRIS_GAIN_PARAM = 'Caustics Compensation Basecolor Multiply'
IRIS_GAIN_SWITCH = 'Use Caustics Compensation'
IRIS_SOFTNESS_PARAM = 'Iris Mask Softness'
DEFAULT_IRIS_RADIUS = 0.1634

EYE_TEXTURE_SIZE = 1024

# The hair shader's names for what colour the hair is.
HAIR_MELANIN_PARAM = 'hairMelanin'
HAIR_REDNESS_PARAM = 'hairRedness'
HAIR_DYE_PARAM = 'hairDye'
HAIR_ROUGHNESS_PARAM = 'HairRoughness'

# Melanin gives the colour of light that went through one strand, which is far darker than a head
# of hair reads once light has bounced around inside it. The root lifts it to about what is seen.
HAIR_ALBEDO_POWER = 0.5

# Which of a cards group's textures is its coverage, in either card layout.
CARDS_COVERAGE_INDEX = 1

# How much of its own texture the iris fills. The rest is a margin the eye shader never shows.
IRIS_FILL = 0.8

_IRIS_UV = """
return (UV - 0.5f) / max(Radius * 2.0f, 0.001f) * %.3ff + 0.5f;
""" % IRIS_FILL

_EYE_COMPOSE = """
const float D = length(UV - 0.5f);
const float Mask = 1.0f - smoothstep(Radius - Softness, Radius, D);
return lerp(Sclera, saturate(Iris * Gain), Mask);
"""


def _log(msg):
    unreal.log('[MetaHuman] ' + str(msg))


def _warn(msg):
    unreal.log_warning('[MetaHuman] ' + str(msg))


def _tools():
    return unreal.AssetToolsHelpers.get_asset_tools()


def _world():
    return unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()


def _package(asset):
    return asset.get_path_name().split('.')[0]


def _folder(asset):
    return _package(asset).rpartition('/')[0]


# ---------------------------------------------------------------------------
# Reading the source material
# ---------------------------------------------------------------------------

def _is_instance(material):
    return isinstance(material, unreal.MaterialInstanceConstant)


def _texture(material, name):
    if _is_instance(material):
        return MEL.get_material_instance_texture_parameter_value(material, name)
    return MEL.get_material_default_texture_parameter_value(material, name)


def _scalar(material, name, fallback):
    names = [str(n) for n in MEL.get_scalar_parameter_names(material)]
    if name not in names:
        return fallback
    if _is_instance(material):
        return MEL.get_material_instance_scalar_parameter_value(material, name)
    return MEL.get_material_default_scalar_parameter_value(material, name)


def _switch(material, name, fallback):
    names = [str(n) for n in MEL.get_static_switch_parameter_names(material)]
    if name not in names:
        return fallback
    if _is_instance(material):
        return MEL.get_material_instance_static_switch_parameter_value(material, name)
    return MEL.get_material_default_static_switch_parameter_value(material, name)


def _vector(material, name):
    if _is_instance(material):
        return MEL.get_material_instance_vector_parameter_value(material, name)
    return MEL.get_material_default_vector_parameter_value(material, name)


def _usable(texture, normal):
    """Whether a texture can sit on the master's sampler and is worth putting there."""
    if not isinstance(texture, unreal.Texture2D):
        return False
    # The flat placeholders a baked material leaves on the parameters it no longer reads.
    if texture.get_name().lower().startswith('t_flat_'):
        return False
    # A virtual texture needs a virtual sampler, and the masters do not declare one.
    if texture.get_editor_property('virtual_texture_streaming'):
        return False
    is_normal = (texture.get_editor_property('compression_settings')
                 == unreal.TextureCompressionSettings.TC_NORMALMAP)
    if normal:
        return is_normal
    return not is_normal and texture.get_editor_property('srgb')


def _find_texture(material, wanted, normal=False):
    """The first usable texture among the named parameters, compared without case."""
    by_name = {str(n).lower(): n for n in MEL.get_texture_parameter_names(material)}
    for name in wanted:
        if name in by_name:
            texture = _texture(material, by_name[name])
            if _usable(texture, normal):
                return texture
    return None


def _find_tint(material):
    by_name = {str(n).lower(): n for n in MEL.get_vector_parameter_names(material)}
    for name in TINT_NAMES:
        if name in by_name:
            return _vector(material, by_name[name])
    return None


def _is_opaque(material):
    base = material.get_base_material()
    if base is None:
        return True
    return base.get_editor_property('blend_mode') in (unreal.BlendMode.BLEND_OPAQUE,
                                                      unreal.BlendMode.BLEND_MASKED)


def classify(slot_name, material):
    slot = str(slot_name).lower()
    for prefix, kind in SLOT_KINDS:
        if slot.startswith(prefix):
            return kind
    # An opaque master cannot stand in for a surface that was see-through.
    if material is not None and not _is_opaque(material):
        return HIDE
    return SURFACE


def _source_of(material):
    """The material a slot held before conversion, or the material itself if it never was."""
    if material is None:
        return None
    tag = EAL.get_metadata_tag(material, SOURCE_TAG)
    if tag:
        return unreal.load_asset(tag)
    return material


def _is_fort(material):
    return material is not None and material.get_path_name().startswith('/MobFort/')


# ---------------------------------------------------------------------------
# Tool materials
# ---------------------------------------------------------------------------

def _custom(mat, code, output_type, input_names, description, x, y):
    node = MEL.create_material_expression(mat, unreal.MaterialExpressionCustom, x, y)
    node.set_editor_property('code', code)
    node.set_editor_property('output_type', output_type)
    node.set_editor_property('description', description)
    inputs = []
    for name in input_names:
        pin = unreal.CustomInput()
        pin.set_editor_property('input_name', name)
        inputs.append(pin)
    node.set_editor_property('inputs', inputs)
    return node


def _finish_tool(mat):
    for error in MEL.recompile_material(mat):
        _warn('%s: %s' % (mat.get_name(), error))
    fort_version.stamp(mat)
    EAL.save_loaded_asset(mat, only_if_is_dirty=False)
    _log('built ' + _package(mat))
    return mat


def build_hide_material():
    """A material that draws nothing, for the overlay meshes a lit eye needs and these do not."""
    if EAL.does_asset_exist(HIDE_MATERIAL):
        return unreal.load_asset(HIDE_MATERIAL)

    package, _, name = HIDE_MATERIAL.rpartition('/')
    mat = _tools().create_asset(name, package, unreal.Material, unreal.MaterialFactoryNew())
    mat.set_editor_property('shading_model', unreal.MaterialShadingModel.MSM_UNLIT)
    mat.set_editor_property('blend_mode', unreal.BlendMode.BLEND_MASKED)
    mat.set_editor_property('used_with_skeletal_mesh', True)
    mat.set_editor_property('used_with_morph_targets', True)

    zero = MEL.create_material_expression(mat, unreal.MaterialExpressionConstant, -300, 0)
    zero.set_editor_property('r', 0.0)
    MEL.connect_material_property(zero, '', unreal.MaterialProperty.MP_OPACITY_MASK)
    return _finish_tool(mat)


def build_eye_bake_material():
    """The material that lays an iris into the middle of a sclera. Built once and reused."""
    if EAL.does_asset_exist(EYE_BAKE_MATERIAL):
        return unreal.load_asset(EYE_BAKE_MATERIAL)

    package, _, name = EYE_BAKE_MATERIAL.rpartition('/')
    mat = _tools().create_asset(name, package, unreal.Material, unreal.MaterialFactoryNew())
    mat.set_editor_property('material_domain', unreal.MaterialDomain.MD_UI)
    mat.set_editor_property('blend_mode', unreal.BlendMode.BLEND_OPAQUE)

    white = unreal.load_asset(WHITE)

    def scalar(param, default, y):
        node = MEL.create_material_expression(mat, unreal.MaterialExpressionScalarParameter,
                                              -1200, y)
        node.set_editor_property('parameter_name', param)
        node.set_editor_property('default_value', default)
        return node

    def sample(param, y):
        node = MEL.create_material_expression(
            mat, unreal.MaterialExpressionTextureSampleParameter2D, -600, y)
        node.set_editor_property('parameter_name', param)
        node.set_editor_property('texture', white)
        node.set_editor_property('sampler_type', unreal.MaterialSamplerType.SAMPLERTYPE_COLOR)
        return node

    uv = MEL.create_material_expression(mat, unreal.MaterialExpressionTextureCoordinate, -1200, 0)
    radius = scalar('Radius', DEFAULT_IRIS_RADIUS, 200)
    softness = scalar('Softness', 0.02, 320)
    gain = scalar('Gain', 1.0, 440)

    iris_uv = _custom(mat, _IRIS_UV, unreal.CustomMaterialOutputType.CMOT_FLOAT2,
                      ['UV', 'Radius'], 'IrisUV', -900, 100)
    MEL.connect_material_expressions(uv, '', iris_uv, 'UV')
    MEL.connect_material_expressions(radius, '', iris_uv, 'Radius')

    sclera = sample('Sclera', -100)
    iris = sample('Iris', 150)
    MEL.connect_material_expressions(iris_uv, '', iris, 'UVs')

    compose = _custom(mat, _EYE_COMPOSE, unreal.CustomMaterialOutputType.CMOT_FLOAT3,
                      ['UV', 'Sclera', 'Iris', 'Radius', 'Softness', 'Gain'], 'EyeCompose',
                      -250, 100)
    MEL.connect_material_expressions(uv, '', compose, 'UV')
    MEL.connect_material_expressions(sclera, 'RGB', compose, 'Sclera')
    MEL.connect_material_expressions(iris, 'RGB', compose, 'Iris')
    MEL.connect_material_expressions(radius, '', compose, 'Radius')
    MEL.connect_material_expressions(softness, '', compose, 'Softness')
    MEL.connect_material_expressions(gain, '', compose, 'Gain')
    MEL.connect_material_property(compose, '', unreal.MaterialProperty.MP_EMISSIVE_COLOR)
    return _finish_tool(mat)


def bake_eye(source, output_path):
    """Writes a source eye material's sclera and iris out as one base colour. Returns it, or None."""
    sclera = _find_texture(source, SCLERA_NAMES)
    iris = _find_texture(source, IRIS_NAMES)
    if sclera is None or iris is None:
        _warn('%s names no sclera or no iris texture, so its eye keeps the placeholder'
              % source.get_name())
        return None

    gain = 1.0
    if _switch(source, IRIS_GAIN_SWITCH, False):
        gain = _scalar(source, IRIS_GAIN_PARAM, 1.0)

    # A texture the editor has not finished building draws as its grey placeholder, with no error.
    unreal.SystemLibrary.execute_console_command(
        None, 'MobFort.MakeTexturesReady %s %s' % (sclera.get_path_name(), iris.get_path_name()))

    instance = unreal.MaterialLibrary.create_dynamic_material_instance(
        _world(), build_eye_bake_material())
    instance.set_texture_parameter_value('Sclera', sclera)
    instance.set_texture_parameter_value('Iris', iris)
    instance.set_scalar_parameter_value('Radius',
                                        _scalar(source, IRIS_RADIUS_PARAM, DEFAULT_IRIS_RADIUS))
    instance.set_scalar_parameter_value('Softness',
                                        max(_scalar(source, IRIS_SOFTNESS_PARAM, 0.02), 0.005))
    instance.set_scalar_parameter_value('Gain', gain)

    # Linear half float, and converted to a colour texture afterwards. Asking for an 8 bit sRGB
    # target instead trips an engine check while the static texture builds.
    target = KRL.create_render_target2d(_world(), EYE_TEXTURE_SIZE, EYE_TEXTURE_SIZE,
                                        unreal.TextureRenderTargetFormat.RTF_RGBA16F,
                                        unreal.LinearColor(0.0, 0.0, 0.0, 1.0), False)
    KRL.draw_material_to_render_target(_world(), target, instance)

    # An existing texture is drawn over, not replaced: deleting one an instance still points at
    # fails, and the new one then lands beside it under a numbered name.
    if EAL.does_asset_exist(output_path):
        texture = unreal.load_asset(output_path)
        KRL.convert_render_target_to_texture2d_editor_only(_world(), target, texture)
    else:
        texture = KRL.render_target_create_static_texture2d_editor_only(
            target, output_path, unreal.TextureCompressionSettings.TC_HDR,
            unreal.TextureMipGenSettings.TMGS_FROM_TEXTURE_GROUP)
    if texture is None:
        _warn('%s produced no eye texture' % source.get_name())
        return None

    texture.set_editor_properties({
        'compression_settings': unreal.TextureCompressionSettings.TC_DEFAULT,
        'srgb': True,
        'lod_group': unreal.TextureGroup.TEXTUREGROUP_CHARACTER,
    })
    EAL.save_loaded_asset(texture, only_if_is_dirty=False)
    return texture


# ---------------------------------------------------------------------------
# One instance per source material
# ---------------------------------------------------------------------------

def _short_name(source):
    name = source.get_name()
    for prefix in ('MI_', 'M_'):
        if name.startswith(prefix):
            return name[len(prefix):]
    return name


def build_instance(source, kind, folder, skin_amount=1.0):
    """Makes or refreshes the Fort instance standing in for one source material."""
    short = _short_name(source)
    name = INSTANCE_PREFIX + short
    path = '%s/%s' % (folder, name)

    if EAL.does_asset_exist(path):
        instance = unreal.load_asset(path)
        MEL.clear_all_material_instance_parameters(instance)
    else:
        instance = _tools().create_asset(name, folder, unreal.MaterialInstanceConstant,
                                         unreal.MaterialInstanceConstantFactoryNew())
    MEL.set_material_instance_parent(instance, unreal.load_asset(CHARACTER_MASTER))

    notes = []
    if kind == EYE:
        base_color = bake_eye(source, '%s/%s%s_BC' % (folder, TEXTURE_PREFIX, short))
        normal = _find_texture(source, SCLERA_NORMAL_NAMES, normal=True)
    else:
        base_color = _find_texture(source, BASE_COLOR_NAMES)
        normal = _find_texture(source, NORMAL_NAMES, normal=True)

    if base_color is not None:
        MEL.set_material_instance_texture_parameter_value(instance, 'BaseColor', base_color)
    else:
        tint = _find_tint(source) if kind == SURFACE else None
        if tint is not None:
            MEL.set_material_instance_vector_parameter_value(instance, 'Tint', tint)
            notes.append('tint only')
        else:
            notes.append('NO BASE COLOUR')

    if normal is not None:
        MEL.set_material_instance_texture_parameter_value(instance, 'Normal', normal)
    else:
        notes.append('no normal')

    is_skin = kind == SKIN
    MEL.set_material_instance_static_switch_parameter_value(instance, 'bSkin', is_skin)
    MEL.set_material_instance_static_switch_parameter_value(instance, 'bUnderglow', is_skin)
    if is_skin:
        MEL.set_material_instance_scalar_parameter_value(instance, 'SkinAmount', skin_amount)
    MEL.set_material_instance_scalar_parameter_value(instance, 'Roughness', ROUGHNESS[kind])

    MEL.update_material_instance(instance)
    EAL.set_metadata_tag(instance, SOURCE_TAG, _package(source))
    fort_version.stamp(instance)
    EAL.save_loaded_asset(instance, only_if_is_dirty=False)

    _log('  %-8s %s -> %s%s' % (kind, source.get_name(), name,
                                ' (%s)' % ', '.join(notes) if notes else ''))
    return instance


# ---------------------------------------------------------------------------
# Hair
# ---------------------------------------------------------------------------

# HairAbsorptionToColor in HairShadingCommon.ush, at its default azimuthal roughness of 0.3.
_HAIR_D = (5.969 - 0.215 * 0.3 + 2.532 * 0.3 ** 2 - 10.73 * 0.3 ** 3 + 5.574 * 0.3 ** 4
           + 0.245 * 0.3 ** 5)


def hair_color(melanin, redness, dye=(1.0, 1.0, 1.0)):
    """GetHairColorFromMelanin from the engine's hair shading, lifted to an albedo."""
    melanin = min(max(melanin, 0.0), 1.0)
    redness = min(max(redness, 0.0), 1.0)
    amount = -math.log(max(1.0 - melanin, 0.0001))
    eumelanin = amount * (1.0 - redness)
    pheomelanin = amount * redness

    color = []
    for channel, (eu, pheo) in enumerate(((0.506, 0.343), (0.841, 0.733), (1.653, 1.924))):
        dyed = min(max(dye[channel], 0.0001), 1.0)
        absorption = eumelanin * eu + pheomelanin * pheo + (math.log(dyed) / _HAIR_D) ** 2
        color.append(math.exp(-math.sqrt(absorption) * _HAIR_D) ** HAIR_ALBEDO_POWER)
    return unreal.LinearColor(color[0], color[1], color[2], 1.0)


def _cards_slot_name(cards):
    """Which material slot a cards group draws with."""
    # Read out of the exported text: the property is not one scripting can ask for by name.
    match = re.search(r'MaterialSlotName="([^"]*)"', cards.export_text())
    return match.group(1) if match else ''


def _groom_material(groom, slot_name, overrides):
    """The material a groom slot draws with: the component's override, else the asset's own."""
    for index, slot in enumerate(groom.get_editor_property('hair_groups_materials')):
        if str(slot.get_editor_property('slot_name')) == slot_name:
            if index < len(overrides) and overrides[index] is not None:
                return overrides[index]
            return slot.get_editor_property('material')
    return None


def convert_groom(groom, overrides=()):
    """Puts a groom's cards meshes on M_FortHair. Returns the static meshes it converted.

    Only the most detailed cards mesh of each group is converted. The rest are the same hair with
    fewer cards, and a static mesh can carry them as its own LODs if they are wanted.
    """
    if not EAL.does_asset_exist(HAIR_MASTER):
        _warn('M_FortHair is missing. Run Fort -> Rebuild Materials, then convert again.')
        return []

    best = {}
    for cards in groom.get_editor_property('hair_groups_cards'):
        if cards.get_editor_property('imported_mesh') is None:
            continue
        group = cards.get_editor_property('group_index')
        if group not in best or (cards.get_editor_property('lod_index')
                                 < best[group].get_editor_property('lod_index')):
            best[group] = cards

    if not best:
        _warn('%s has no cards mesh, so there is no hair to convert. Its strands are not read.'
              % groom.get_name())
        return []

    folder = '%s/%s' % (_folder(groom), OUTPUT_SUBFOLDER)
    meshes = []
    for group in sorted(best):
        cards = best[group]
        mesh = cards.get_editor_property('imported_mesh')
        source = _groom_material(groom, _cards_slot_name(cards), overrides)
        textures = list(cards.get_editor_property('textures').get_editor_property('textures'))
        coverage = textures[CARDS_COVERAGE_INDEX] if len(textures) > CARDS_COVERAGE_INDEX else None

        name = '%s%s_Group%d' % (INSTANCE_PREFIX, groom.get_name(), group)
        path = '%s/%s' % (folder, name)
        if EAL.does_asset_exist(path):
            instance = unreal.load_asset(path)
            MEL.clear_all_material_instance_parameters(instance)
        else:
            instance = _tools().create_asset(name, folder, unreal.MaterialInstanceConstant,
                                             unreal.MaterialInstanceConstantFactoryNew())
        MEL.set_material_instance_parent(instance, unreal.load_asset(HAIR_MASTER))

        notes = []
        if coverage is not None:
            MEL.set_material_instance_texture_parameter_value(instance, 'Coverage', coverage)
        else:
            notes.append('NO COVERAGE')

        if source is not None:
            dye = (1.0, 1.0, 1.0)
            if HAIR_DYE_PARAM in [str(n) for n in MEL.get_vector_parameter_names(source)]:
                value = _vector(source, HAIR_DYE_PARAM)
                dye = (value.r, value.g, value.b)
            tint = hair_color(_scalar(source, HAIR_MELANIN_PARAM, 0.5),
                              _scalar(source, HAIR_REDNESS_PARAM, 0.0), dye)
            MEL.set_material_instance_vector_parameter_value(instance, 'Tint', tint)
            MEL.set_material_instance_scalar_parameter_value(
                instance, 'Roughness', _scalar(source, HAIR_ROUGHNESS_PARAM, 0.5))
        else:
            notes.append('no colour')

        MEL.update_material_instance(instance)
        fort_version.stamp(instance)
        EAL.save_loaded_asset(instance, only_if_is_dirty=False)

        slots = list(mesh.static_materials)
        for slot in slots:
            slot.material_interface = instance
        mesh.modify()
        mesh.set_editor_property('static_materials', slots)
        EAL.save_loaded_asset(mesh, only_if_is_dirty=False)

        _log('  hair     %s -> %s on %s%s' % (groom.get_name(), name, _package(mesh),
                                              ' (%s)' % ', '.join(notes) if notes else ''))
        meshes.append(mesh)
    return meshes


# ---------------------------------------------------------------------------
# Meshes
# ---------------------------------------------------------------------------

def convert(mesh_or_path, assign=True):
    """Converts every material slot on one skeletal mesh. Returns {slot index: material}.

    With assign off the instances are built and nothing on the mesh changes, which is a way to see
    what a conversion would make before letting it.
    """
    mesh = unreal.load_asset(mesh_or_path) if isinstance(mesh_or_path, str) else mesh_or_path
    if not isinstance(mesh, unreal.SkeletalMesh):
        _warn('%s is not a skeletal mesh' % mesh_or_path)
        return {}

    folder = '%s/%s' % (_folder(mesh), OUTPUT_SUBFOLDER)
    _log('%s' % _package(mesh))

    slots = list(mesh.materials)
    made = {}
    result = {}
    hidden = 0

    for index, slot in enumerate(slots):
        current = slot.material_interface
        if _is_fort(current):
            result[index] = current
            continue

        source = _source_of(current)
        if source is None:
            continue

        kind = classify(slot.material_slot_name, source)
        if kind == HIDE:
            result[index] = build_hide_material()
            hidden += 1
            continue

        key = source.get_path_name()
        if key not in made:
            made[key] = build_instance(source, kind, folder)
        result[index] = made[key]

    if hidden:
        _log('  %d overlay slot(s) hidden' % hidden)

    if assign:
        for index, material in result.items():
            slots[index].material_interface = material
        mesh.modify()
        mesh.set_editor_property('materials', slots)
        EAL.save_loaded_asset(mesh, only_if_is_dirty=False)

    return result


def restore(mesh_or_path):
    """Puts back every material a conversion replaced. Hidden slots have nothing to go back to."""
    mesh = unreal.load_asset(mesh_or_path) if isinstance(mesh_or_path, str) else mesh_or_path
    if not isinstance(mesh, unreal.SkeletalMesh):
        _warn('%s is not a skeletal mesh' % mesh_or_path)
        return 0

    slots = list(mesh.materials)
    count = 0
    for slot in slots:
        current = slot.material_interface
        source = _source_of(current)
        if source is not None and source != current:
            slot.material_interface = source
            count += 1

    if count:
        mesh.modify()
        mesh.set_editor_property('materials', slots)
        EAL.save_loaded_asset(mesh, only_if_is_dirty=False)
    _log('%s: %d slot(s) restored' % (mesh.get_name(), count))
    return count


def _blueprint_parts(blueprint):
    """The skeletal meshes a Blueprint's components name, and the grooms that sit beside them.

    Grooms come back as (asset, the component's override materials), because a character's hair
    colour is on the component and the asset only holds the style's default.
    """
    subsystem = unreal.get_engine_subsystem(unreal.SubobjectDataSubsystem)
    library = unreal.SubobjectDataBlueprintFunctionLibrary

    meshes = []
    grooms = {}
    for handle in subsystem.k2_gather_subobject_data_for_blueprint(blueprint):
        data = subsystem.k2_find_subobject_data_from_handle(handle)
        component = library.get_associated_object(data)
        if isinstance(component, unreal.SkeletalMeshComponent):
            mesh = component.get_editor_property('skeletal_mesh_asset')
            if mesh is not None and mesh not in meshes:
                meshes.append(mesh)
        # By class name, so a project without the groom plugin still loads this file.
        elif component is not None and type(component).__name__ == 'GroomComponent':
            groom = component.get_editor_property('groom_asset')
            if groom is not None:
                grooms[groom.get_path_name()] = (
                    groom, list(component.get_editor_property('override_materials')))
    return meshes, list(grooms.values())


def convert_blueprint(blueprint_path):
    """One MetaHuman by its Blueprint's path. For a script that runs after assembly."""
    return _convert_assets([unreal.load_asset(blueprint_path)])


def convert_selected():
    """Every Blueprint and skeletal mesh selected in the content browser. What the menu calls."""
    return _convert_assets(unreal.EditorUtilityLibrary.get_selected_assets())


def _convert_assets(assets):
    meshes = []
    grooms = []
    for asset in assets:
        if isinstance(asset, unreal.SkeletalMesh):
            found = [asset]
        elif isinstance(asset, unreal.Blueprint):
            found, with_grooms = _blueprint_parts(asset)
            grooms.extend(with_grooms)
        else:
            continue
        meshes.extend(m for m in found if m not in meshes)

    if not meshes:
        _warn('select a MetaHuman Blueprint or its skeletal meshes first')
        return []

    for mesh in meshes:
        convert(mesh)

    hair = []
    for groom, overrides in grooms:
        hair.extend(convert_groom(groom, overrides))

    _log('%d mesh(es) converted' % len(meshes))
    if hair:
        _log('%d hair mesh(es) ready. Attach each to the head bone: %s'
             % (len(hair), ', '.join(_package(m) for m in hair)))
    return meshes
