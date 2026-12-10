"""서버 관리 계정의 비밀번호를 잊은 경우 로컬 콘솔에서 비밀번호 재설정.
사용법: python manage.py reset-password <아이디>
"""
import getpass
import sys
from app import dbconn, hash_password, init_db, now


def main():
    if len(sys.argv) != 3 or sys.argv[1] != 'reset-password':
        print('사용법: python manage.py reset-password <관리자 아이디>')
        sys.exit(2)
    init_db(examples=False)
    username = sys.argv[2]
    with dbconn() as db:
        user = db.execute('SELECT * FROM users WHERE username=?',(username,)).fetchone()
        if not user:
            sys.exit('해당 계정이 없습니다.')
    one = getpass.getpass('새 비밀번호 (12자 이상): ')
    two = getpass.getpass('새 비밀번호 확인: ')
    if len(one) < 12 or one != two:
        sys.exit('비밀번호가 일치하지 않거나 12자 미만입니다.')
    with dbconn() as db:
        db.execute('UPDATE users SET password_hash=?,must_change_password=0,is_active=1 WHERE username=?', (hash_password(one),username))
        db.execute('INSERT INTO audit_logs(actor_name,event,detail,created_at) VALUES(?,?,?,?)', ('콘솔 관리자','계정 비밀번호 재설정', username, now()))
    print('변경했습니다. 다시 로그인해 주세요.')


if __name__ == '__main__':
    main()
