# chair2 중간 거리 포즈별 검사·렌더 확인 (2026-11-24, 실험)

포즈별 지지·장애물·화면 검사(`--pose-checks`)와 공통 화면 잘림 기준(`micut_place/framing.py`)을 적용하고,
chair2 후보를 실제 VRM 렌더·합성으로 확인한 기록이다. 좌표는 이 사진의 진단용이며 일반 규칙이 아니다.
스케일은 `bench=0.47 m` **가정값**이다(실측 아님. `spatial_info.json` 의 `calibrated` 표시만으로 실측 보정이라 하지 않는다).

## 재현

```bash
# 1) 전체 연결: 변환 → 부착 → 탐색 렌더 → 포즈별 배치(Jev) → 렌더 → 합성 → 검증
python tools/run_pipeline.py --input-dir data/chair2_v5 --pose-candidates data/chair2_v5_pose/pose_candidates.json \
  --model "model/<file>.vrm" --out out/pipeline_chair2 --selector jev
# 2) 비교용 기준 메시 (같은 부착 후보)
python -m micut_place combo --input-dir data/chair2_v5 --pose-candidates out/pipeline_chair2/run/pose_candidates_with_ref.json \
  --preset-library human/data/presets_v060.json --manifest data/stand_model_manifest.json --selector rule \
  --stand-shape data/stand_shape.npz --out out/mid_chair2_conv/ref_mesh
# 3) 대표 위치 렌더·합성·검증·비교 시트 (26 렌더)
python tools/verify_pose_positions.py --combo-dir out/pipeline_chair2/place --ref-mesh-dir out/mid_chair2_conv/ref_mesh \
  --cases examples/diagnostics/chair2_mid_cases.json --input-dir data/chair2_v5 --manifest data/stand_model_manifest.json \
  --model "model/<file>.vrm" --out out/mid_chair2_conv/renders
```

비교 시트: `out/mid_chair2_conv/renders/sheet.png`·`sheet.html`·`sheet.csv`, 전체 기록 `results.json`.
이전 임시 연결(0.6.5 baked 로 combo 교체) 실행: `out/mid_chair2/renders/` (아래 "이전 실행과 차이"). out/ 은 커밋 대상 아님.

## 포즈 출처

- 변환기: `presets/tools/combo-to-pose` (micut-presets `feat/combo-to-pose` 사본을 받은 그대로. 원격 브랜치와 직접 대조하지
  않았다). 원본 후보(라이브러리 0.6.0)의 combo 를 **바꾸지 않고** `--all` 로 구웠다. 5개 모두 `ok`, `ik_supported: true`, base B01.
  엔진 상태: c0~c3 "수치 검사 통과", c4 "보정·제한 적용"(손 목표가 팔 길이 밖이라 0.6 cm 당김).
- 변환기 데이터(presets 0.6.5)와 후보 `preset_library_version`(0.6.0)이 다르다 → `preset_version_differs: true` 기록.
  배치 분류는 후보와 같은 0.6.0 라이브러리로 했다(0.6.5 로 하면 버전 불일치로 `PRESET_LIBRARY_MISMATCH`).
- 부착은 사본 `pose_candidates_with_ref.json` 에만: `pose_ref = poses_runtime/<cid>.json`(그 파일 기준),
  `pose_id = gen_<cid>`(변환기 README 예시, **임시**: 생성 책임 미합의). 변환 파일의 `input_combo_sha256` 과 후보 combo 의
  JS JSON 해시 일치 확인(5/5).
- 배치가 render_input 으로 복사한 pose_ref 의 SHA-256 은 원본과 26/26 일치. `preserve` 는 후보 값 그대로 전달
  (c3 `완전 하트`, 나머지 `[]`). IK 적용 여부는 `unknown`(보고 필드 없음).
- c0(MV09, 벽 기대기)는 변환은 됐지만 배치에서 `UNSUPPORTED_REQUIREMENT`(벽 미구현)로 제외.
- 비교 포즈: c1 브이(한 손 들어 올림), c4 미쿠 양팔(0.6.0 정의: 수평으로 벌림, 폭 1.20 m). c2 손 인사·c3 하트는 4곳만.

## 검사별로 보는 것

| 검사 | 형상 | 보는 것 | 못 보는 것 |
|---|---|---|---|
| 기준 상자 | stand_default 외형 상자 | 모든 높이에 최대 폭 → 낮은 물체도 크게 충돌 | 포즈 차이 |
| 기준 메시 | stand_default 메시 5 cm 높이 띠 볼록 껍질 | 높이별 실제 폭 | 이 포즈의 팔·손 |
| 포즈 몸 캡슐 (필수) | 탐색 렌더 캡슐 14개 + 5 cm | 이 포즈의 몸통·팔다리 | 머리카락·치마, 캡슐 밖 정점(약 15%) |
| 포즈 외형 상자 (경고) | 탐색 렌더 외형 상자 | 머리카락·치마 포함 상한 | 높이별 폭 |
| 포즈 발 지지 (필수) | 탐색 렌더 IK 발 접촉점 + 가정 발바닥 0.24×0.09 m | 관측 허용 바닥·의심 점 10 cm | 실제 발바닥 면적 |
| 렌더 `penetration_scene` | 렌더 메시 모든 정점 | 관측 표면 뒤 1 cm~두께(0.06 m) | 미관측 뒷면·하부, 두께보다 깊은 관통 |

관측되지 않은 바닥·공간은 빈 공간으로 보지 않는다(통과 아님). 탐색 렌더는 x0.1 z0.9 한 곳이며 다른 위치에 옮겨 쓴 오차는
외형 상자 경계 3.1~10.1 cm(원거리에서 큼, 시선·머리카락), 발 접촉점 0 cm였다.

## 위치 풀 (격자 1,935곳, 위치 사유 통과 512곳)

| | 기준 상자 | 기준 메시 | c1 브이 | c2 인사 | c3 하트 | c4 양팔 |
|---|---|---|---|---|---|---|
| eligible | 17 | 82 | 49 | 49 | 45 | 23 |
| 그중 중간 거리(z 1.5~3 m) | 0 | 12 | 8 | 8 | 8 | 6 |
| unknown (선택 제외) | 20 | 4 | 31 | 31 | 31 | 13 |

## 렌더 결과 (실제 변환 포즈, 768×1024, 합성 포함, 26건)

vtx = 프레임 안 정점 비율(정점 수 분모, 면적 아님). "포즈별"은 렌더 전 예측, "렌더"는 렌더 보고 기준 필수 검사.

| 위치 | 거리 | 기준 상자 / 기준 메시 | c1 브이 포즈별 → 렌더 | c4 양팔 포즈별 → 렌더 | c2·c3 렌더 |
|---|---|---|---|---|---|
| A x0.0 z1.6 | 1.60 m | 탈락(벤치) / 통과 | 통과 → 통과, 전신 | 통과 → 통과, 전신 | 둘 다 통과 |
| M2 x0.0 z1.7 | 1.70 m | 탈락 / 통과 | 통과 → 통과 | 통과 → 통과 | — |
| M3 x0.2 z1.5 | 1.51 m | 탈락 / 통과 | 통과 → 통과 | unknown → **unknown** (vtx 0.9975, 손끝이 오른쪽 경계, 부위 확인 불가) | — |
| N_OLD x0.0 z1.2 (기존 근거리) | 1.20 m | 통과 / 통과 | 통과 → 통과 | unknown → 통과(전신) | 둘 다 통과 |
| SEL x0.0 z1.3 (선택) | 1.30 m | 탈락 / 통과 | 통과 → 통과 | 통과 → 통과 | 둘 다 통과 |
| F_OLD x-1.5 z3.2 (기존 원거리) | 3.53 m | unknown / 통과 | 탈락 → 실패: 오른 아래팔 잘림 (vtx 0.988) | 탈락 → 실패: 오른손 잘림 (0.920) | c2 실패(오른손, 0.954), c3 통과 |
| F_NEW x-1.0 z3.4 | 3.54 m | 탈락 / 통과 | 통과 → 통과 (작게 보이지만 전신) | 통과 → 통과 | — |
| B x0.7 z1.5 (실험) | 1.66 m | 탈락(랙 받침) / 잘림 | unknown → 실패 (vtx 0.939) | 탈락 → 실패: 왼손 잘림 (0.845) | — |
| D x-1.3 z2.2 (실험) | 2.56 m | 탈락(바닥 바벨) / 잘림 | 탈락 → 실패: 머리·몸통 잘림 (0.471) | 탈락 → 실패 (0.471) | — |
| C x0.8 z2.4 | — | 지지 실패 | 렌더 안 함: 라벨 없는 바닥판 띠, 기하 확인 전 통과시키지 않음 | | |
| E x-0.8 z2.7 | — | 위치 탈락 | 렌더 안 함: 바벨 위 부적합 사례 유지 | | |

- 렌더한 26건 모두 렌더러 사진 물체 관통 검사가 실행됐고(`depth.npy`·`masks.png`·`depth_validity.png` 전달) 관통 0,
  다리 IK 도달·접지, 실제 발 접촉점 기준 발 지지 통과, 사진 물체 가림 0.
- 실제 렌더 외형 상자는 A·M2·M3 와 SEL(c4)에서 벤치 점 45~3,425개와 겹쳤지만 몸 캡슐 여유 0.08~0.37 m, 정점 관통 0. 외형 상자를
  필수로 쓰면 이 위치들이 모두 빠진다 → 선택에는 몸 캡슐(필수)+외형 상자(경고)+렌더 관통 검사(확인)를 쓴다.
- 포즈별 `unknown` 3건은 렌더로 결론이 났다: c4 N_OLD·c3 F_OLD는 전신 통과, c4 M3는 렌더 후에도 unknown(선택 제외 유지).
- c1 B는 렌더 전 unknown 이었고 렌더에서 vtx 0.939 (<0.95)로 실패. 렌더 전 상자 예측만으로 통과로 섞지 않은 것이 맞았다.
- 기존 원거리 F_OLD: 기준 메시는 통과였지만 실제 포즈는 c1·c2·c4에서 손·팔이 잘렸다(c3 하트만 통과).
  이전 임시 연결 실행(0.6.5 B02)에서는 발 지지 실패도 있었으나, 실제 0.6.0 combo(B01)에서는 발 지지 통과.

## 선택

- 파이프라인 1회 실행: 선택지 12개(포즈 4 × 위치 3, 포즈별 검사 eligible 만, unknown 제외)를 Jev 에 보냄.
  Jev(`jev-1.14.0`, 실제 호출, 0.22 s)가 **c4 양팔 @ x0.0 z1.3** 을 골랐다(신뢰도 0.19, 2위 c2 0.23 vs 0.26 — 차이 작음).
  규칙 1순위는 c1 @ x0.2 z1.3. Jev 입력은 좌표·ID 없는 글 요약과 화면 기준 지시문.
- 선택 결과는 렌더 후 검사 `pass_checked` (전신, 관통 0, 가림 0) → `out/pipeline_chair2/final.jpg`.
  실패했다면 다음 선택지를 최대 3개까지 렌더하도록 돼 있다(이번에는 1회로 끝남).
- 화면 크기 40~65%, 발 아래 여백, 거리 다양화는 순위 실험값이며 필수 조건이 아니다. 자연스러움은 `sheet.png` 로 사람 검토.

## 이전 실행(임시 연결)과 차이

`out/mid_chair2/renders/` 는 0.6.5 baked COL_V/COL_MIKU 로 combo 를 교체한 실행이다(pose_id `tmp_*_v065`). 이번 실행은 실제
후보 combo 를 변환했으므로 포즈 자체가 다르다(예: COL_MIKU 0.6.0 은 수평 T자, 0.6.5 는 머리 위 V자). 판단 근거로는 이번 실행을 쓴다.

## 남은 확인

- 기하: 라벨 없는 바닥판 띠(C)·물체 주변 깊이 번짐, `bench=0.47 m` 실측 여부, 미분류 점 처리 기준.
- 포즈: `pose_ref`·`pose_id` 필드와 생성 책임(지금 `gen_<cid>` 임시), 후보 라이브러리 0.6.0 ↔ 변환기 데이터 0.6.5 정리,
  포즈별 핵심 부위 정의(지금 combo 팔·손 지정에서 추정하는 제안 규칙).
- IK·렌더: 부위별 프레임 안 정점 비율 보고(있으면 c4 M3 같은 부분 잘림 후보도 판정 가능), `penetration_scene` 두께(0.06 m)보다
  깊은 관통 처리, `preserve` 적용·보고.
