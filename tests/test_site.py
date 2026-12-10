"""오프라인 통합 테스트: pytest -q"""
import os
from pathlib import Path
import tempfile

os.environ['DATA_DIR'] = tempfile.mkdtemp(prefix='gampolice_test_')
os.environ['INITIAL_ADMIN_USERNAME'] = 'test_owner'
os.environ['INITIAL_ADMIN_PASSWORD'] = 'temporary-code'

from fastapi.testclient import TestClient
import app


def csrf(client, path):
    html = client.get(path).text
    from html.parser import HTMLParser
    class Parser(HTMLParser):
        def __init__(self): super().__init__(); self.value = None
        def handle_starttag(self, tag, attrs):
            d=dict(attrs)
            if tag == 'input' and d.get('name') == 'csrf': self.value = d.get('value')
    p = Parser(); p.feed(html)
    assert p.value, f'csrf field missing: {path}'
    return p.value, html


def test_public_and_admin_end_to_end():
    with TestClient(app.app, follow_redirects=False) as client:
        assert client.get('/').status_code == 200
        assert client.get('/guides').status_code == 200
        assert client.get('/guide/1').status_code == 200
        assert client.get('/guide/99999').status_code == 404
        assert '시민 가이드 이용 방법' in client.get('/search?q=시민').text
        assert client.get('/admin').status_code == 303
        c, _ = csrf(client, '/admin/login')
        assert client.post('/admin/login', data={'username':'test_owner','password':'wrong','csrf':c}).status_code==401
        assert client.post('/admin/login', data={'username':'test_owner','password':'temporary-code','csrf':'wrong'}).status_code==403
        assert client.post('/admin/login', data={'username':'test_owner','password':'temporary-code','csrf':c}).headers['location']=='/admin/password'
        assert client.get('/admin').headers['location']=='/admin/password'
        c, _ = csrf(client, '/admin/password')
        r=client.post('/admin/password',data={'csrf':c,'current_password':'temporary-code','new_password':'TEST-NET-STRONG-PASSWORD','confirm_password':'TEST-NET-STRONG-PASSWORD'})
        assert r.headers['location']=='/admin'
        c, html = csrf(client, '/admin')
        assert '운영 현황' in html
        assert client.get('/admin/content').status_code==200
        assert client.get('/admin/users').status_code==200
        r=client.post('/admin/category/new',data={'csrf':c,'title':'교통 안내'})
        assert r.status_code == 303
        with app.dbconn() as db:
            cid=db.execute("SELECT id FROM categories WHERE title='교통 안내'").fetchone()[0]
        r=client.post('/admin/guide/new',data={'csrf':c,'category_id':cid,'title':'운전 가이드'})
        assert r.status_code == 303
        gid=int(r.headers['location'].split('/')[-2])
        with app.dbconn() as db:
            g=db.execute('SELECT * FROM guides WHERE id=?',(gid,)).fetchone()
            loaded=g['version']
        # Inactive draft cannot be accessed publicly.
        assert client.get(f'/guide/{gid}').status_code==404
        payload={'csrf':c,'loaded_version':loaded,'title':'운전 가이드','body_html':'<p>운전 중 신고 가이드</p><script>alert(1)</script><img src="https://bad.example/payload">','status':'published','category_id':cid}
        assert client.post(f'/admin/guide/{gid}/save',data=payload).status_code==303
        public=client.get(f'/guide/{gid}').text
        assert '운전 중 신고 가이드' in public
        assert '<script>' not in public
        assert 'bad.example' not in public
        assert '운전 가이드' in client.get('/search?q=운전').text
        # Stale edit must be blocked
        again=client.post(f'/admin/guide/{gid}/save',data=payload)
        assert again.status_code==303
        assert '다른 관리자가 먼저' in client.get(f'/admin/guide/{gid}/edit').text
        hist=client.get(f'/admin/guide/{gid}/history')
        assert hist.status_code==200 and '복원' in hist.text
        with app.dbconn() as db:
            revisions=db.execute('SELECT * FROM revisions WHERE guide_id=? ORDER BY id',(gid,)).fetchall()
        r=client.post(f'/admin/guide/{gid}/restore/{revisions[0]["id"]}',data={'csrf':c})
        assert r.status_code==303
        assert client.get(f'/guide/{gid}').status_code==404 # restored draft
        assert client.post('/admin/users/new',data={'csrf':c,'username':'test_editor','password':'verylong-editor-pass'}).status_code==303
        assert 'test_editor' in client.get('/admin/users').text
        with app.dbconn() as db:
            eid=db.execute("SELECT id FROM users WHERE username='test_editor'").fetchone()['id']
        assert client.post(f'/admin/users/{eid}/toggle',data={'csrf':c}).status_code==303
        with app.dbconn() as db:
            assert db.execute("SELECT is_active FROM users WHERE id=?",(eid,)).fetchone()[0]==0


def test_sanitizer_password():
    assert '<script>' not in app.clean_html('<script>alert(1)</script>')
    assert 'evil' not in app.clean_html('<img src="https://evil.example/a.png">')
    assert '/media/abcdefabcdef.webp' in app.clean_html('<img src="/media/abcdefabcdef.webp">')
    pass_hash=app.hash_password('some strong pass 001')
    assert app.verify_password('some strong pass 001',pass_hash)
    assert not app.verify_password('other',pass_hash)
