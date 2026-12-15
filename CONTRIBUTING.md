# 기여 안내 (Contributing)

`explain_me`는 특정 벤더나 외부 패키지에 종속되지 않는 이식 가능한 시각 설명 Agent Skill을 지향합니다. 이슈 제보와 풀 리퀘스트를 환영합니다.

## 설계 원칙

1. **무의존성 유지**: `scripts/ui_harness.py`와 테스트는 외부 패키지 설치 없이 **Python 3.9+ 표준 라이브러리**만으로 동작해야 합니다.
2. **독립적이고 안전한 SVG**: 모든 SVG 산출물과 예제는 외부 폰트·스크립트·원격 이미지 없이 단독으로 열려야 하며, 라이트·다크 테마(`prefers-color-scheme: dark`)를 모두 지원해야 합니다.
3. **호스트 중립성**: `SKILL.md`와 `references/` 지침은 Codex, Claude Code, Gemini CLI 등 여러 에이전트 호스트에서 공통으로 작동하도록 특정 벤더 전용 도구를 필수 전제로 삼지 않습니다.

## 제출 전 로컬 검증

풀 리퀘스트를 올리기 전에 아래 두 가지를 실행해 모두 통과하는지 확인해주세요.

```sh
# 1. 선택 하네스·갤러리·SVG 린터 단위 테스트
python3 -m unittest discover -s tests -v

# 2. 저장소 SVG 문서 엄격 검사 (글자 크기·박스와 뷰포트 이탈·겹침·다크 테마 확인)
python3 scripts/ui_harness.py lint --strict docs/overview.svg
python3 scripts/ui_harness.py lint --strict docs/overview-mobile.svg
```
