# 변경 이력 (Changelog)

주요 기능 추가와 변경 내역을 버전별로 기록합니다.

## [0.2.0] - 2026-12-16

### 추가됨 (Added)
- **정식 Python 패키지 및 `explain-me` CLI (`pyproject.toml`, `src/explain_me/`)**: 외부 런타임 의존성 없이(`Python 3.9+` 표준 라이브러리 전용) `pip` / `uvx`로 설치·실행 가능한 패키지 구조 도입 (기존 스킬 번들용 `scripts/ui_harness.py` 하위 호환 래퍼 유지).
- **표준 MCP 서버 (`explain-me mcp`)**: JSON-RPC 2.0 `stdio`(개행 구분 및 `Content-Length` 프레이밍 겸용) 기반으로 `lint_svg`, `init_drafts`, `inspect_drafts`, `build_gallery`, `record_selection`, `get_selection_status` 6종 도구를 노출하여 Codex, Claude Code, Claude Desktop, Cursor, Gemini CLI 등에서 MCP 서버로 직접 연결 가능.
- **무의존성 SVG 정적 기하·가독성·WCAG 명암비 린터 (`explain-me lint [--strict]`)**:
  - 라이트(`:root`) 및 다크(`@media (prefers-color-scheme: dark)`) CSS 변수를 각각 해석해 텍스트와 배경 `<rect>` 간 **WCAG 2.1 AA 명암비(`low_contrast`, 일반 텍스트 `4.5:1`, 대형 텍스트 `3.0:1`)** 정적 검증.
  - 한글·전각 문자 폭 가중치를 반영한 카드 박스 이탈(`container_overflow`), `viewBox` 이탈(`viewbox_overflow`), 텍스트 겹침(`text_overlap`), `11px` 미만 폰트(`small_font`), 중복 `id` 및 다크 테마 누락(`missing_dark_theme`) 검출.
- **초기 시안 워크스페이스 스캐폴딩 (`explain-me init`)**: 테마·명암비 기준을 충족하는 기본 SVG 시안 골격과 `manifest.json` 자동 생성.
- **HTML 비교 갤러리 고도화 (`assets/ui-selection.html`)**: 2개 시안 나란히 비교(스크롤 동기화), OS 테마와 무관한 `시스템 테마 | 라이트 | 다크` SVG 렌더링 실시간 전환, 선택 시 부분 수정 메모(`note`) 전달, 키보드 단축키, 원샷 로컬 서버(`serve --once`) 지원.
- **오픈소스 인프라**: MIT `LICENSE`, `CONTRIBUTING.md`, Python 3.11~3.13 매트릭스 및 패키지 설치 검증 GitHub Actions CI(`.github/workflows/ci.yml`).

## [0.1.0] - 2026-11-28

### 추가됨 (Added)
- 개념·사건·비교·절차·문서·시스템을 근거 기반으로 설명하는 `SKILL.md` 및 `references/repository-analysis.md`(`declared / intended / recorded / observed` 구분) 초기 공개.
- 유동 시안 개수 및 호스트 내부 / HTML 갤러리 선택을 지원하는 `ui_harness.py`, `assets/ui-selection.html`, `docs/overview*.svg` 구성.
