# 감다뒤 경찰서 — Render 공개 주소 만들기

현재 소스는 FastAPI + SQLite로 개발되었습니다. **Render 서버에는 GitHub/GitLab/Bitbucket 코드 저장소가 필요합니다.** Render 연결만으로 현재 컴퓨터에 있는 ZIP을 자동 배포할 수는 없습니다.

## 시작하기

1. [GitHub](https://github.com/new)에서 새로운 저장소(예: `gamdadwi-police-guide`)를 만듭니다. 보안을 위해 **Public**이어도 이 ZIP에는 비밀번호와 데이터베이스가 포함되지 않았지만, 원한다면 **Private**으로 만들어도 됩니다. Render에 GitHub 저장소 접근 권한을 부여해야 합니다.
2. 이 ZIP 파일의 내용을 압축 해제하고, **압축 내부의 파일과 폴더**를 저장소 최상위에 업로드합니다(`app.py`, `render.yaml`, `templates/`, `static/` 등).
3. `data/guide.sqlite3`, `data/.session_secret`, `.env` 파일은 절대 업로드하지 마세요. 배포용 ZIP에는 원래 포함하지 않았습니다.
4. Render에서 **Blueprint**를 만들고 해당 GitHub 저장소의 `render.yaml`을 선택합니다. [Blueprint 생성 화면](https://dashboard.render.com/blueprint/new)
5. **비용 확인**: 해당 구성은 `starter` 유료 웹 서비스와 1GB 영구 디스크를 사용합니다. 비용과 결제 설정을 확인한 뒤에만 적용하세요.
6. 환경변수 `INITIAL_ADMIN_PASSWORD`를 요구하면 **새롭게 만든 12자 이상의 강한 비밀번호**를 Render 화면에 입력하세요. 채팅에 공유한 짧은 초기 비밀번호를 재사용하지 마세요.
7. 변경사항을 검토해 승인하고 배포가 완료되면 Render가 `https://...onrender.com` 공개 주소를 제공합니다. 시민은 공개 주소로, 관리자는 `https://...onrender.com/admin/login`으로 접속합니다.

## 영구 데이터 및 운영

- `render.yaml`은 `DATA_DIR=/var/data`로 설정하고, 1GB 영구 디스크를 `/var/data`에 마운트합니다. SQLite DB, 업로드 이미지, 세션 파일은 여기에 저장됩니다.
- 초기 관리자 ID는 `gampolice0510`으로 설정돼 있으며, 첫 로그인에는 비밀번호 변경이 요구됩니다.
- 로고와 캐릭터는 사용하지 않았습니다.
- 콘텐츠 편집 및 수정 이력은 사이트의 관리자 화면에서 관리할 수 있습니다.
- 실제 운영 중 정기적인 데이터 백업과 사이트 보안 업데이트를 권장합니다.
- 추후 독립 도메인을 연결하면 `TRUSTED_HOSTS` 설정에 도메인을 추가해야 합니다.

## 주의

Render 무료 웹 서비스는 로컬 파일이 재배포/재시작 때 사라질 수 있어 이 프로젝트의 영구 저장에는 적절하지 않습니다. 무료 요금제로 변경하려면 SQLite와 업로드 저장소를 영구적인 외부 서비스로 분리하는 추가 개발이 필요합니다.
