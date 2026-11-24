# CHANGELOG

## Unreleased — 2026-11-19

- `tools/combo-to-pose/` 추가: 조합(combo) → IK `pose_ref` 파일 변환기. 작업창 엔진 복사본(`engine/`)으로 이 저장소의 `library.json`·`combos/`를 읽어 굽는다. 데이터(라이브러리·조합·baked)는 바뀌지 않음

## 0.6.5 — 2026-11-18 (저장소 최초 게시)

이전 사본(소연님 `data/presets_v060.json`, 민재님 `poses/` = 2026-11-16 export)과의 차이입니다.

**파츠 추가** (기존 ID·키 변경 없음)
- 다리: L01 `kneeIn`(안짱다리), L01·L02·L07 `heel`(까치발)
- 팔: A14 가슴에 손 얹기, A15 머리 위에 손 얹기, A16 등 뒤로(뒷짐), A17 턱 괴기
- 손가락: H13 엄지 척, H14 고양이 손, H15 손가락 총, H16 새끼손가락 걸기
- 협동 세트: C10 뒷짐, C11 냥냥
- 표정: E12 고양이 입, E13 득의, E14 곤란·수줍음, E15 눈 감고 활짝 웃음, E16 째려보기
- C08 대파: 조절값 `hold`(잡는 위치) 추가. 대파가 머리·몸통을 관통하는지 검사 추가
- ⚠ 호환 주의(예외): C08이 팔을 차지하지 않게 바뀜(`coop.C08.arms`가 `["A08", null]` → `[null, null]`). C08 조합에 팔을 따로 적지 않으면 이제 A01(내린 팔)이 됨. 대파가 머리를 뚫던 문제를 고치려고 바꿨고, 이 변경을 쓰는 조합은 COL_LEEK 하나뿐이라 PATCH에 포함함

**조합 수정** (baked 포즈 27개 중 20개 변경)
- MV01, MV02, MV04, MV07, MV08, MV11, MV13, MV14
- 컬렉션 12종 전부: 체중 이동·고개 갸웃·표정 등. 갸루피스는 양손이 기본, 대파는 사용자 레퍼런스 기준, 꽃받침은 팔토시가 턱 아래에서 겹치던 문제 해결
- 바뀐 이유는 각 조합의 `meta.remaining`에 있음

**조합 추가**
- EX01 뒷짐 한 발 들기(사용자 레퍼런스 `references/EX01_figure_a.png`): B04 + L06 + C10 + 고개 갸웃 + 눈 감기. 카드 없음
- 작업창 카메라에 `high`(위에서 내려다봄) 시점 추가(렌더용, 관절 값과 무관)

**기타**
- `library/presets.json` 추가: 라이브러리 + 조합을 합친 파일(Pose repo `data/presets_v060.json`과 같은 구조)
- `reference/miku_body.json`은 `{value, basis}` 항목만 남기고, 뼈 51개 위치·기준점은 `reference/miku_bones.json`으로 분리(Pose 코드가 그대로 읽도록)
- A16 뒷짐·C10 기본 손 위치를 팔 길이 안으로 조정(위 2cm·앞 1cm). EX01 baked 값도 다시 추출
- 모든 MV 조합에 `schema` 필드 추가
- `reference/miku_body.json`: 추정값을 실측값으로 교체
