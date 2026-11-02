"""Export the posed, normalized stand mesh in model-local metres for placement checks.

  blender --background MODEL.blend --python-exit-code 1 --python tools/export_stand_shape.py -- \
      --placement P.json --spatial S.json --out out/stand_shape

Reuses micut_ik.blender_adapter.prepare_model (same pose/scale/anchor as the renderer) and writes
  stand_shape.npz   local_vertices (N,3), faces (M,3), foot_weight (N,), world_vertices (N,3) for self-check
  model_manifest.json  the adapter manifest for the same placement
Local frame = manifest normalized_local_bounds_m frame: +Y up, +Z character front, feet anchor at origin.
Read-only for the source .blend.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import bpy  # noqa: E402
from micut_ik.contracts import Placement, camera_contract  # noqa: E402
from micut_ik.blender_adapter import evaluated_vertices, prepare_model  # noqa: E402


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--placement', required=True)
    p.add_argument('--spatial', required=True)
    p.add_argument('--profile', default=str(ROOT/'examples/model_profile.json'))
    p.add_argument('--out', required=True)
    args = p.parse_args(sys.argv[sys.argv.index('--')+1:])
    load = lambda f: json.loads(Path(f).read_text(encoding='utf-8-sig'))
    profile = load(args.profile)
    placement = Placement.parse(load(args.placement))
    camera = camera_contract(load(args.spatial))
    manifest, world_points = prepare_model(profile, placement, camera)

    meshes = [bpy.data.objects[n] for n in profile['mesh_names']]
    rows = evaluated_vertices(meshes)  # same order as world_points
    a = np.array(placement.anchor_position)
    f = np.array(manifest['facing_direction_geometry'])
    r = np.array([f[2], 0., -f[0]])
    world = np.array(world_points)
    d = world-a
    local = np.stack([d @ r, d[:, 1], d @ f], 1)

    weights, faces, offset = [], [], 0
    for obj in meshes:
        groups = {n: obj.vertex_groups[n].index for names in profile['foot_groups'].values()
                  for n in names if n in obj.vertex_groups}
        wanted = set(groups.values())
        for v in obj.data.vertices:
            weights.append(sum(g.weight for g in v.groups if g.group in wanted))
        for poly in obj.data.polygons:
            vs = list(poly.vertices)
            faces.extend([offset+vs[0], offset+vs[i], offset+vs[i+1]] for i in range(1, len(vs)-1))
        offset += len(obj.data.vertices)
    assert offset == len(world)

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out/'stand_shape.npz', local_vertices=local.astype(np.float64),
                        faces=np.array(faces, np.int32), foot_weight=np.array(weights, np.float32),
                        world_vertices=world, anchor=a, facing=f)
    source = Path(bpy.data.filepath)
    manifest['source_file_sha256'] = hashlib.sha256(source.read_bytes()).hexdigest()
    manifest['source_file_name'] = source.name
    manifest['render_environment'] = {'engine': 'Blender Cycles CPU', 'blender': bpy.app.version_string}
    manifest['shape_export'] = {'file': 'stand_shape.npz', 'vertices': len(world), 'triangles': len(faces),
                                'local_frame': 'x = right of facing (r=[f_z,0,-f_x]), y up, z = facing',
                                'foot_groups': profile['foot_groups'],
                                'feet_weight_threshold': profile['feet_weight_threshold']}
    (out/'model_manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print('MICUT_SHAPE', json.dumps({'out': str(out), 'vertices': len(world), 'triangles': len(faces)}))


if __name__ == '__main__':
    main()
