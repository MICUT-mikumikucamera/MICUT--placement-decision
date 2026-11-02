# micut_inspect — 기하 산출물 분석 도구

사진 위에 물체 라벨·영역, 후보 ID·영역·중심점, 선택 픽셀의 깊이·월드 좌표를 표시해
"내가 보는 위치 == 코드가 읽는 위치"를 확인한다. 입력 폴더는 읽기 전용이다.

## 실행

```bash
# 헤드리스: 픽셀 인덱스 u(열),v(행) 질의 → 오버레이 PNG + report.json
python -m micut_inspect --input-dir data --out out/sample1 --pick 200,850 --pick 695,461

# 대화형: hover 시 상태바에 값 표시, 클릭으로 선택 (1 원본 / 2 물체 / 3 후보 / u 취소 / s 저장)
python -m micut_inspect --input-dir data --out out/sample1 --show

python -m pytest -q tests
```

출력: `overlay_objects.png`, `overlay_candidates.png` (원본과 같은 좌표, 오른쪽에 범례),
`report.json` (입력 경고, 물체·후보 통계, 선택 픽셀), `picks.json` (대화형 선택).

## 좌표 규약

- 픽셀 인덱스 `(u, v)` ↔ 배열 `[v, u]`. 픽셀 중심 이미지 좌표 = `(u + 0.5, v + 0.5)`.
- 깊이 = 카메라 z (m). `p_world = R @ p_cam + t`, 역변환 `R.T`. R 은 det≈-1 (축 반전 포함).
- 물체 ID(`masks.png`)와 후보 ID(`candidates.png`)는 별개. 물체는 JSON label 로 찾는다.

## 표시 기호 (후보 오버레이)

- `X`: JSON `center_world` 를 재투영한 위치 / `◇`: 후보 마스크의 픽셀 무게중심 (월드 중심 아님)
- 빨강 줄무늬: 바닥 후보 ∩ table, 자홍 줄무늬: 바닥 후보 ∩ 미분류

---

# micut_place — 기본 서기 배치 (수동 / 규칙 / Jev)

`micut_inspect` 로 읽은 기하 입력과 `stand_model_manifest.json` 으로 기본 서기 위치를 검사·선택하고,
IK·렌더 협의 계약의 렌더 입력을 내보낸다. 착석은 구현되어 있지 않다 ([docs/SEATING_PREP.md](docs/SEATING_PREP.md)).

```bash
# 수동: 분석 도구에서 고른 바닥 픽셀. 검사 통과 시에만 렌더 입력 출력
python -m micut_place manual --input-dir data --manifest data/stand_model_manifest.json --pick 150,900 --out out/stand_manual
#   --connection-test : 배치 검사는 실패했지만 관측 바닥점인 경우 연결 확인용으로 출력 (유효 배치 아님)

# 자동: 격자 후보 생성·검사 → 규칙 순위 → Jev Choice (TYPESAFE_API_KEY 없으면 규칙 폴백)
python -m micut_place auto --input-dir data --manifest data/stand_model_manifest.json --selector jev --out out/stand_auto
#   --selector rule / --jev-mock resp.json / --jev-min-confidence X / --render-report CAND_ID=report.json

# 렌더 (팀 VRM 렌더러, npm 의존성 필요) 후 외형 상자 근사와 비교
node tools/render_vrm.mjs --model "model/<file>.vrm" --spatial out/stand_manual/render_input/spatial_info.json \
  --placement out/stand_manual/render_input/placement.json --out out/render_manual
python -m micut_place compare-render --decision out/stand_manual/decision.json --render-report out/render_manual/vrm_render_report.json
```

출력: `render_input/placement.json`(계약 필드만), `render_input/spatial_info.json`(원본 바이트 복사),
`decision.json`(선택 출처·사유·검사·Jev 기록), `candidates.json`, `overlay_stand.png`.

## 실제 메시 검사 · Blender 렌더 · 깊이 합성

```bash
B="C:/Program Files/Blender Foundation/Blender 5.1/blender.exe"   # 계약은 5.2, 5.1.2 에서 동작 확인
# 1) 서기 메시 내보내기 (모델 1회). micut_ik.blender_adapter.prepare_model 그대로 사용 → data/stand_shape.npz 로 복사
"$B" --background model/legend_pretty_miku_look.blend --python-exit-code 1 --python tools/export_stand_shape.py -- \
  --placement out/stand_manual/render_input/placement.json --spatial data/spatial_info.json --out out/stand_shape
# 2) --shape 를 주면 상자 대신 실제 메시로 화면·충돌·발바닥·가림 검사
python -m micut_place auto --input-dir data --manifest data/stand_model_manifest.json --shape data/stand_shape.npz --out out/stand_auto_mesh
# 3) Blender 렌더 (팀 렌더러) → 사진 깊이를 반영한 합성
"$B" --background model/legend_pretty_miku_look.blend --python-exit-code 1 --python tools/render_stand.py -- \
  --placement out/stand_manual/render_input/placement.json --spatial data/spatial_info.json --out out/blender_render_manual
python -m micut_place compose --input-dir data --manifest data/stand_model_manifest.json --shape data/stand_shape.npz \
  --render-dir out/blender_render_manual --out out/compose_manual
```

메시 모드 판정: `framing_mesh`(렌더러 projection_report 와 같은 정점 bbox, in_frame/cropped), `observed_obstacles`
(높이 5cm 띠별 메시 볼록 껍질+5cm vs 관측 점), 발바닥 = 발 vertex group 정점, `visibility`(정점별 사진 깊이 비교:
free/surface/hidden/off_image), `unobserved_collision`: 관측면 뒤 정점만 있으면 `accepted_occluded`(합성에서 가려지므로
허용, 2026-11-02 결정), 화면 밖·깊이 없음 정점이 있으면 `unknown`. 관측된 물체와의 충돌(`observed_obstacles`)은 그대로 제외 사유.
잘림 허용: `--policy policies/stand_allow_crop.json`(메시 모드만). 잘린 후보는 `CROPPED_ALLOWED` 경고와 화면 안 정점 비율
(`visible_vertex_fraction`, `head_visible_fraction`)을 기록하고 전신 후보 뒤로 순위가 밀린다. `min_visible_vertex_fraction` 로 하한 설정.
깊이 경계 틈으로 캐릭터가 비쳐 보이는 것은 사진과 같은 동작이므로 보정하지 않는다.
합성 출력: `composite_depth.png`, `composite_flat.png`, `occlusion_mask.png`(하늘=보임, 자홍=실제 물체에 가려짐), `compose_report.json`.

## Jev API 키

키는 코드에 넣지 않는다. 우선순위: 환경 변수 `TYPESAFE_API_KEY` > `--jev-key-file` > 저장소 루트 `.env`
(`TYPESAFE_API_KEY=...` 한 줄, 커밋 금지) > `%USERPROFILE%\.typesafe\api_key`.

```powershell
[Environment]::SetEnvironmentVariable('TYPESAFE_API_KEY', '<키>', 'User')   # 영구 (VS Code 재시작 후 적용)
# 또는 재시작 없이: 키 한 줄을 파일로
New-Item -ItemType Directory -Force "$HOME\.typesafe" | Out-Null; Set-Content -NoNewline -Encoding ascii "$HOME\.typesafe\api_key" '<키>'
python -m micut_place jev-ping --out out/jev_ping   # 실제 API 연결 확인 (장면 데이터 없음, 배치 결정 아님)
```

## 판정 기준 요약

- 필수(실패 시 제외): 바닥 후보 ∩ floor 라벨, 바닥 높이 ±5cm, 가정 발바닥(0.24×0.09m) 표본이 관측 바닥 위,
  발 영역 10cm 안에 받침·미분류 점 없음, 외형 상자 범위(+5cm) 안에 관측된 높은 장애물 없음, 확정 잘림 아님.
- 화면 판정은 manifest 외형 상자 투영: `guaranteed_in_frame` / `possibly_cropped`(불확실, 렌더로 확인) /
  `certainly_cropped`(상자의 한 면이 통째로 화면 밖 → 메시가 그 면에 닿으므로 잘림 확정).
- 상자 모드(`--shape` 없음): `unobserved_collision=unknown`, `body_collision`·`foot_contact_ik`·`render_framing`=`not_checked`.
  메시 모드는 아래 "실제 메시 검사" 참고.
- Jev 에는 불투명 키(A, B…)와 좌표 없는 요약만 보낸다. 확률은 구도 선호 신호일 뿐 안전성 근거가 아니다.
- `decision.json` 스키마(`micut.stand_decision/0.1`)와 정책 수치는 **제안이며 미합의**다.
