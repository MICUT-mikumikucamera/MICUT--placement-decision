# combo 렌더 입력 형식 예시 (합성 입력)

**실제 통합 결과가 아니다.** `micut_place combo`가 `render_input/`에 쓰는 형식을 보여 주는 예시다.

- `sit_pose_ref/placement.json`: chair2 실제 geometry.v5 위에, 테스트용 합성 착석 후보를 넣어 만든 결과다.
  - 합성 후보는 포즈 쪽 예시의 B05 따라하기 후보를 복사하고, 제안 필드 `pose_ref`와 `pose_id: gen_c5`를 붙인 것이다.
  - `pose_ref`는 placement.json 기준 상대 경로이고, 이 폴더의 `poses_runtime/gen_c5.json`을 가리킨다.
  - `preserve`는 원본 후보 값을 그대로 옮긴 것이다. IK가 이 값을 적용하는지는 확인되지 않았다.
- `poses_runtime/gen_c5.json`: 뼈 1개(Head)만 있는 최소 작업창 export 항목이다. IK 테스트(`tests/preset_pose.test.mjs`)와 같은 형식이다. 렌더해도 의미 있는 포즈가 아니다.
- **검증 범위:** `node micut_place/check_render_input.mjs placement examples/combo_synthetic/sit_pose_ref/placement.json poses`로 IK의 렌더 전 검사(`loadPoseRef` + `validatePlacement`)만 통과를 확인했다. 렌더는 실행하지 않았다.
- **등록 포즈 예시는 두지 않았다.** 등록 pose_id 경로는 등록 파일의 combo 해시가 일치할 때만 열린다. 지금 `poses/`에는 해시가 없고, 합성 해시로 만든 예시를 실제 `poses/`에 대고 렌더하면 다른 포즈(v0.6.5)가 렌더되기 때문이다.
