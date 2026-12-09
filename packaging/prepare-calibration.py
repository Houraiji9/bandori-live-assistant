"""Keep only fields read by load_builtin_reference; never ship personal evidence paths."""
import hashlib
import json
from pathlib import Path
import sys
from types import SimpleNamespace

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))
from early_sync import load_builtin_reference
from engine import Options

original = root / 'presets/cn/challenge_789/early_ap_reference.json'
payload = json.loads(original.read_text(encoding='utf-8'))
calibration = payload['calibration']
minimal = {
    'parameters': calibration['parameters'],
    'display': {key: calibration['display'][key] for key in
                ('width', 'height', 'backend', 'host_platform', 'refresh_hz', 'refresh_tolerance_hz')},
    'observer': calibration['observer'], 'window': calibration['window'],
    'runs': [{key: run[key] for key in ('result_sha256', 'song', 'difficulty', 'ap', 'counts',
                                       'max_combo', 'samples_ms')} for run in calibration['runs']],
}
packed = {'schema': payload['schema'], 'preset_id': payload['preset_id'], 'calibration': minimal,
          'calibration_sha256': hashlib.sha256(json.dumps(minimal, ensure_ascii=False, sort_keys=True,
              separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()}
target = root / 'packaging/generated/early_ap_reference.json'
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(json.dumps(packed, ensure_ascii=False, indent=2), encoding='utf-8')
params = calibration['parameters']
options = Options(song=789, diff='expert', region='cn', profile='AP',
                           **{key:value for key,value in params.items() if key not in
                              ('song','difficulty_code','region_code','profile_code')})
arguments = dict(frame_size=(1280,720), backend='minitouch', refresh_hz=120)
before = load_builtin_reference(options, preset_path=original, **arguments)
after = load_builtin_reference(options, preset_path=target, **arguments)
assert before is not None and after is not None
for key in ('center','mad','lower','upper','samples','configuration','window','observer','run_count','conditions','environment'):
    assert getattr(before, key) == getattr(after, key), key
print('Sanitized calibration accepted by load_builtin_reference with unchanged values')
