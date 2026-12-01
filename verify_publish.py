"""Read published files over HTTPS without credentials; verify this run's data."""
import csv
import io
import json
import os
from pathlib import Path
import time
import urllib.request

expected=json.loads(Path('data/latest.json').read_text(encoding='utf-8'))
base='https://raw.githubusercontent.com/ryanfu810/fanacy/main/data/'
run_id=os.environ['GITHUB_RUN_ID']
for attempt in range(8):
    try:
        files={}
        names=['latest.json','latest.md']
        if expected['fund']:
            names.append('016702_nav.csv')
        for name in names:
            # A query avoids serving a CDN snapshot from an earlier run.
            url=base+name+'?run='+run_id+'&attempt='+str(attempt)
            with urllib.request.urlopen(url,timeout=20) as response:
                assert response.status==200
                files[name]=response.read().decode('utf-8')
        published=json.loads(files['latest.json'])
        assert published==expected, 'Published JSON does not match this run'
        assert run_id in files['latest.md'], 'Published Markdown belongs to a different run'
        if expected['fund']:
            nav=list(csv.DictReader(io.StringIO(files['016702_nav.csv'])))
            assert len(nav)==len(expected['fund']['history'])
            assert nav[-1]['date']==expected['fund']['nav_date']
            assert float(nav[-1]['nav'])==expected['fund']['nav']
        print('Anonymous public HTTPS verification passed for run '+run_id)
        for name in names:
            print(base+name)
        break
    except Exception as error:
        if attempt==7:
            raise
        print('Public read not ready, retrying: '+str(error))
        time.sleep(10)
