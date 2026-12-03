import json, os, socket, sqlite3, subprocess, tempfile, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path
from migrate import migrate
from index_usage import index_once

root=Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as tmp:
    db=Path(tmp)/'fixture.sqlite3'; c=sqlite3.connect(db)
    c.executescript('''CREATE TABLE requests(id INTEGER PRIMARY KEY,started REAL,finished REAL,method TEXT,path TEXT,request_headers TEXT,status INTEGER,response_headers TEXT,outcome TEXT,error TEXT); CREATE TABLE body_chunks(request_id INTEGER,direction TEXT,seq INTEGER,data BLOB,PRIMARY KEY(request_id,direction,seq));''')
    c.execute('INSERT INTO requests VALUES(1,1,2,?,?,?,?,?,?,?)',('POST','/fixture','{}',200,'{}','ok',None))
    expected=('hello 雪 <script>alert(1)</script> '+ 'x'*70000).encode()+b'\x00\xff'
    c.executemany('INSERT INTO body_chunks VALUES(?,?,?,?)',[(1,'request',1,expected[40000:]),(1,'request',0,expected[:40000]),(1,'response',0,b'data: one\n\n'),(1,'response',1,b'data: two\n\n')]); c.commit()
    sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1];sock.close()
    proc=subprocess.Popen(['python3',str(root/'app.py')],env={**os.environ,'TRAFFIC_DB':str(db),'PORT':str(port)},stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    base=f'http://127.0.0.1:{port}'
    def get(path):
        with urllib.request.urlopen(base+path,timeout=5) as r:return r.read()
    def js(path):return json.loads(get(path))
    try:
        for _ in range(50):
            try: js('/api/health');break
            except OSError: time.sleep(.05)
        assert js('/api/archive')['available'] is False
        assert js('/api/requests?method=POST&status=200')['rows'][0]['id']==1
        assert js('/api/requests?since=2')['rows']==[]
        assert js('/api/requests')['rows'][0]['duration_ms']==1000
        assert js('/api/request?id=1')['duration_ms']==1000
        assert js('/api/outputs')['rows']==[]  # Non-model traffic stays out of the library.
        c.execute('INSERT INTO requests VALUES(2,3,4,?,?,?,?,?,?,?)',('POST','/v1/responses','{}',200,'{}','complete',None))
        response=json.dumps({'model':'fixture-model','output':[{'type':'message','role':'assistant','content':[{'type':'output_text','text':'Readable model answer'}]}],'usage':{'input_tokens':10,'output_tokens':3,'total_tokens':13}}).encode()
        prompt=json.dumps({'model':'fixture-model','instructions':'Be clear','input':'Explain the result'}).encode()
        c.executemany('INSERT INTO body_chunks VALUES(?,?,?,?)',[(2,'request',0,prompt),(2,'response',0,response[:25]),(2,'response',1,response[25:])]);c.commit()
        output=js('/api/outputs')['rows'][0]
        assert output['model']=='fixture-model' and output['prompt_preview']=='Explain the result'
        assert output['output_preview']=='Readable model answer'
        assert js('/api/outputs?model=fixture')['rows'][0]['id']==2
        assert js('/api/outputs?model=missing')['rows']==[]
        parsed=js('/api/exchange?id=2')
        assert parsed['output'][0]['text']=='Readable model answer'
        assert [x['text'] for x in parsed['prompt']]==['Be clear','Explain the result']
        assert parsed['usage']['total_tokens']==13
        assert 'request_headers' not in parsed and 'response_headers' not in parsed
        try: get('/api/requests?since=not-a-date')
        except urllib.error.HTTPError as e: assert e.code==400
        else: raise AssertionError('invalid timestamp accepted')
        assert get('/api/body?id=1&direction=request&download=1')==expected
        assert get('/api/body?id=1&direction=response&download=1')==b'data: one\n\ndata: two\n\n'
        assert js('/api/body?id=1&direction=request&offset=65536')['total']==len(expected)
        c.execute('CREATE TABLE archive_records(host TEXT,source TEXT,path TEXT,record_id TEXT,timestamp TEXT,content_json TEXT,content_sha256 TEXT,imported_at TEXT,PRIMARY KEY(host,source,path,record_id))')
        content=json.dumps({'role':'user','content':'snow 雪 <img src=x onerror=alert(1)>','tool_result':'done'},ensure_ascii=False)
        c.execute('INSERT INTO archive_records VALUES(?,?,?,?,?,?,?,?)',('fixture','codex_jsonl','/session/a','abc','1700000000',content,'hash','today'));c.commit()
        assert js('/api/archive?host=fixture&source=codex_jsonl&search=snow')['rows'][0]['record_id']=='abc'
        q=urllib.parse.urlencode({'host':'fixture','source':'codex_jsonl','path':'/session/a','record_id':'abc'})
        assert json.loads(js('/api/archive-record?'+q)['content_json'])['content'].startswith('snow 雪')
        c.executemany('INSERT INTO archive_records VALUES(?,?,?,?,?,?,?,?)',[
            ('fixture','codex_jsonl','/session/a',str(n),'1700000000',json.dumps({'role':'assistant','content':f'indexed test {n} 50%_ snow 雪'}),'hash','today') for n in range(35)])
        c.commit()
        migrate(str(db),batch_size=10)
        index_once(str(db))
        assert js('/api/summary')['tokens']['total']==13
        assert js('/api/summary')['tokens']['with_usage']==1
        assert js('/api/summary')['models']==['fixture-model']
        assert js('/api/outputs?model=fixture')['rows'][0]['id']==2
        assert js('/api/outputs?model=other')['rows']==[]
        assert js('/api/summary')['search_index'] is True
        assert js('/api/summary')['archive_count']==36
        assert js('/api/summary')['archive_sessions']==1
        assert js('/api/summary')['archive_hosts']==['fixture']
        assert js('/api/archive?search=indexed')['more'] is True
        assert len(js('/api/archive?search=50%25_')['rows'])==30
        assert js('/api/archive?search=snow')['rows']
        assert js('/api/archive?search=%22+OR+anything+--')['rows']==[]
        assert js('/api/archive?sort=oldest')['rows'][0]['record_id']=='abc'
        assert js('/api/archive')['rows'][0]['record_id']=='34'
        assert js('/api/archive')['rows'][0]['preview']
        session=js('/api/archive-session?host=fixture&source=codex_jsonl&path=/session/a')
        assert len(session['rows'])==30 and session['more']
        rest=js('/api/archive-session?host=fixture&source=codex_jsonl&path=/session/a&after='+str(session['next_cursor']))
        assert len(rest['rows'])==6 and not rest['more']
        assert not set(x['record_id'] for x in session['rows']) & set(x['record_id'] for x in rest['rows'])
        try: urllib.request.urlopen(urllib.request.Request(base+'/api/requests',data=b'{}',method='POST'))
        except urllib.error.HTTPError as e: assert e.code==405
        else: raise AssertionError('write accepted')
        assert b'textContent' in get('/app.js') and b'innerHTML' not in get('/app.js')
        assert get('/favicon.svg').startswith(b'<svg') and get('/apple-touch-icon.png').startswith(b'\x89PNG') and get('/favicon.ico')[:4]==b'\0\0\1\0'
        assert c.execute('SELECT count(*) FROM requests').fetchone()[0]==2
        print('Fixture checks passed: missing archive, filters, streamed/binary bodies, Unicode, HTML, archive content, read-only methods.')
    finally:
        proc.terminate();proc.wait();c.close()
