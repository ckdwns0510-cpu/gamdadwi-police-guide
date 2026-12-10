# 감다뒤 경찰서 시민 가이드 — 무료 배포 안내 (Render + Neon)

## 구성

- **Render Free 웹 서비스** — 무료 `*.onrender.com` 주소. 15분 동안 접속이 없으면 잠들 수 있으며 첫 접속은 지연됩니다.
- **Neon Free PostgreSQL** — 관리자, 시민 가이드, 수정 이력, 업로드한 이미지 모두 DB에 저장합니다. Render 서버 재시작으로 사라지지 않습니다.
- **로컬 실행** — `DATABASE_URL` 환경변수가 없으면 SQLite를 사용합니다. 단, Render에서는 DATABASE_URL을 꼭 설정해야 합니다.

## 배포 순서

1. [Neon](https://console.neon.tech/)에서 무료 프로젝트를 만듭니다. 안전한 Postgres 연결 문자열을 복사합니다 (`sslmode=require` 포함).
2. Render 웹 서비스 또는 Blueprint에 연결된 `DATABASE_URL` 환경변수에 Neon의 연결 문자열을 **비공개로** 설정합니다.
3. `INITIAL_ADMIN_PASSWORD`에 충분히 긴 **새 비밀번호**를 설정합니다. 예전 채팅의 짧은 비밀번호는 사용하지 마세요. `INITIAL_ADMIN_USERNAME=gampolice0510`은 설정되어 있습니다.
4. `SESSION_SECRET`은 Render가 자동 생성합니다. `COOKIE_SECURE=1`이므로 HTTPS로 접속합니다.
5. GitHub 저장소의 `render.yaml`을 연결해 무료 서비스를 배포합니다. 또는 Render 대시보드에서 Python 무료 웹 서비스를 생성합니다.
6. 배포 후 `https://<서비스명>.onrender.com`에서 시민 사이트, `/admin/login`에서 관리자 페이지를 확인합니다. 첫 로그인 시 비밀번호 변경이 필수입니다.

## 중요 참고사항

- DB 연결 정보나 사용자 비밀번호를 GitHub에 올리면 안 됩니다.
- Render 무료 서버는 대기 상태에서 다시 깨워야 하며 요청 제한이 있습니다.
- Neon 무료 DB도 사용량·저장량 한도가 있습니다. 중요한 가이드 데이터는 정기적으로 외부에 백업하세요.
- 이미지 파일은 WebP 변환 후 `media_files` 테이블에 저장하므로 무료 서버 재시작 시에도 유지됩니다.
- `DATABASE_URL`을 설정하지 않은 Render 무료 서버는 SQLite를 로컬 디스크에 사용하므로 **재시작 시 데이터가 사라질 수 있습니다.** 반드시 외부 DB를 연결해 사용하세요.
