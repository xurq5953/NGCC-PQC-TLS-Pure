from pathlib import Path
import sys,json
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parents[1]))
import harness
item=json.loads((HERE/'result.json').read_text())[-1]
print('NGCC_RESULT='+json.dumps(harness.primitive(item)))
