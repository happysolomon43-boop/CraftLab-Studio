"""Recipe options that reach the hard-surface stack, stylized shaders and hero checks."""
from visual_asset_engine.construction.contracts import require

HERO = 'HERO_INTERACTIVE'
TIERS = ('BACKGROUND', 'MIDGROUND', HERO)
STYLES = ('cel', 'watercolor', 'clay')
# recipe key -> argument of construction_modelkit.apply_hardsurface_stack
STACK = {'mirror_axis': 'mirror_axis', 'solidify_m': 'solidify_thickness', 'bevel_m': 'bevel_width',
         'bevel_segments': 'bevel_segments', 'bevel_angle_deg': 'bevel_angle_deg',
         'weighted_normal': 'weighted_normal'}


def _number(value, low, high):
    return type(value) in (int, float) and low <= value <= high


def validate_component(component):
    """Check ``tier`` and ``hardsurface`` before Blender starts."""
    name = component.get('id')
    require(component.get('tier') in (None,) + TIERS, f'{name}: tier must be one of {", ".join(TIERS)}')
    if 'hardsurface' not in component:
        return
    options = component['hardsurface']
    require(isinstance(options, dict) and set(options) <= set(STACK), f'{name}: unknown hardsurface option')
    clash = sorted({'bevel', 'modifiers', 'foundation', 'surface_fit'} & set(component))
    require(not clash and component.get('kind') != 'span',
            f'{name}: hardsurface owns the modifier order; remove {", ".join(clash) or "it from a span"}')
    axis = options.get('mirror_axis')
    require(axis is None or (isinstance(axis, list) and len(axis) == 3 and all(type(a) is bool for a in axis)
                             and any(axis)), f'{name}: mirror_axis is three booleans with at least one true')
    require('solidify_m' not in options or _number(options['solidify_m'], 0.002, 1),
            f'{name}: solidify_m is 0.002..1 metres')
    require('bevel_m' not in options or options['bevel_m'] is None or _number(options['bevel_m'], 0.001, 1),
            f'{name}: bevel_m is 0.001..1 metres, or null')
    require(options.get('bevel_segments', 2) in (2, 3), f'{name}: bevel_segments is 2 or 3')
    require(_number(options.get('bevel_angle_deg', 30), 1, 180), f'{name}: bevel_angle_deg is 1..180')
    require(type(options.get('weighted_normal', True)) is bool, f'{name}: weighted_normal is true or false')


def validate_style(material):
    require(material.get('style') in (None,) + STYLES, f'Material style must be one of {", ".join(STYLES)}')
    require(not ('style' in material and 'image' in material), 'A styled material cannot also carry an image')


def finish_component(kit, obj, component):
    """Apply the stack and record the tier on the object so it survives save and reopen."""
    if 'hardsurface' in component:
        kit.apply_hardsurface_stack(obj, **{STACK[k]: v for k, v in component['hardsurface'].items()})
    if 'tier' in component:
        obj['studio_prop_tier'] = component['tier']


def styled_material(bpy, name, material, engine):
    from visual_asset_engine.modeling.stylized_mediums import build_stylized_shader
    color = tuple(material['color'])
    return build_stylized_shader(bpy, name, material['style'], engine=engine, base_color=color,
                                 shadow_color=tuple(c * 0.4 for c in color))['material']


def verify(run, state, objects):
    """Watertightness of every hero mesh, whether or not the policy asks for cut checks.

    Channel and intended-opening checks still need authored declarations.
    """
    heroes = sorted({name for names in state['objects'].values() for name in names
                     if objects[name].get('studio_prop_tier') == HERO and objects[name].type == 'MESH'})
    if not heroes:
        return None
    return run(spec={'units': 'm', 'verify': {'final': heroes[0], 'parts': heroes[1:]}}, verbose=False)
