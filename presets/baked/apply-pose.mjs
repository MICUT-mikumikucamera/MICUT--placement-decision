// For a VRM instance loaded with @pixiv/three-vrm. See README.md first.
export function applyExportedPose(vrm, data, {applyRoot=true, applyRawCorrections=false}={}) {
  vrm.humanoid.resetNormalizedPose();
  const pose=Object.fromEntries(Object.entries(data.bones).map(([name,rotation])=>[name,{rotation,position:data.bone_positions?.[name]||(name==='hips'?data.hips_position:[0,0,0])}]));
  vrm.humanoid.setNormalizedPose(pose);
  if(applyRoot&&data.root_transform){vrm.scene.position.fromArray(data.root_transform.position);vrm.scene.quaternion.fromArray(data.root_transform.rotation);vrm.scene.scale.fromArray(data.root_transform.scale);}
  if(vrm.expressionManager){for(const k of Object.keys(vrm.expressionManager.expressionMap))vrm.expressionManager.setValue(k,0);for(const[k,v]of Object.entries(data.expression))vrm.expressionManager.setValue(k,v);vrm.expressionManager.update();}
  vrm.humanoid.update();vrm.scene.updateMatrixWorld(true);
  vrm.scene.traverse(m=>{if(!m.isSkinnedMesh)return;for(const[k,v]of Object.entries(data.raw_morphs||{})){const i=m.morphTargetDictionary?.[k];if(i!==undefined)m.morphTargetInfluences[i]=v;}});
  // Same source model ONLY. Run after humanoid / animation / spring-bone updates.
  if(applyRawCorrections){
    if(!data.raw_bone_transforms)throw Error('Use poses.json for raw corrections');
    for(const t of data.raw_bone_transforms){const n=vrm.scene.getObjectByName(t.name);if(!n)throw Error('Missing raw bone '+t.name);n.position.fromArray(t.position);n.quaternion.fromArray(t.rotation);n.scale.fromArray(t.scale);}
    const meshes=[];vrm.scene.traverse(m=>{if(m.isSkinnedMesh)meshes.push(m);});
    for(const row of data.mesh_morphs||[]){const m=meshes[row.index];if(!m||m.name!==row.name)throw Error('Model mesh mismatch');for(const[k,v]of Object.entries(row.weights)){const i=m.morphTargetDictionary?.[k];if(i!==undefined)m.morphTargetInfluences[i]=v;}}
  }
  vrm.scene.updateMatrixWorld(true);vrm.scene.traverse(m=>{if(m.isSkinnedMesh)m.skeleton.update();});
}
