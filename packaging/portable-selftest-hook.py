"""Opt-in, device-free checks against the *frozen* runtime and included binaries."""
import os
if os.environ.get('BANDORI_PORTABLE_SELFTEST'):
    import io
    import json
    import struct
    import sys
    import time
    import traceback
    from pathlib import Path
    output = Path(os.environ['BANDORI_PORTABLE_SELFTEST']).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    report = {'frozen': bool(getattr(sys, 'frozen', False)), 'checks': {}, 'device_access': False}
    status = 0
    try:
        import numpy as np
        import av
        from PIL import Image, ImageDraw, ImageFont
        from rapidocr_onnxruntime import RapidOCR
        image = Image.new('RGB', (720, 110), 'white')
        font = ImageFont.truetype(str(Path(os.environ.get('SYSTEMROOT', 'C:/Windows')) / 'Fonts/arial.ttf'), 48)
        ImageDraw.Draw(image).text((20, 20), 'BANDORI 12345', fill='black', font=font)
        ocr = RapidOCR()
        result, elapsed = ocr(np.array(image))
        texts = [item[1] for item in result or []]
        assert any('12345' in text for text in texts), texts
        report['checks']['rapidocr'] = {'texts': texts, 'timings': elapsed, 'actual_onnx_inference': True}
        from coop_line_recognition import RecognitionOnly
        japanese_model = Path(sys._MEIPASS) / 'presets/cn/coop_ocr/japan_PP-OCRv4_rec_mobile.onnx'
        japanese = RecognitionOnly(japanese_model)
        japanese_result, _ = japanese(np.array(image))
        assert japanese_result
        report['checks']['japanese_recognizer'] = {'actual_onnx_inference': True, 'result': japanese_result}

        encoded = io.BytesIO()
        with av.open(encoded, mode='w', format='avi') as container:
            stream = container.add_stream('mpeg4', rate=24)
            stream.width, stream.height, stream.pix_fmt = 64, 64, 'yuv420p'
            for index in range(3):
                frame = av.VideoFrame.from_ndarray(np.full((64, 64, 3), index * 70, dtype=np.uint8), format='rgb24')
                for packet in stream.encode(frame): container.mux(packet)
            for packet in stream.encode(): container.mux(packet)
        with av.open(io.BytesIO(encoded.getvalue())) as container:
            frames = list(container.decode(video=0))
        assert len(frames) == 3
        report['checks']['pyav'] = {'version': av.__version__, 'mpeg4_roundtrip_frames': len(frames)}

        from songbook import ROW
        from ssm_upstream import compile_ssmc, DEFAULT_HELPER
        fixture = output.parent / 'portable-selftest.ssmc'
        fixture.write_bytes(b'SSMC' + struct.pack('<HI', 1, 1) + b'\0' * 6 + ROW.pack(1., .5, 1/6, 0., 1, -1, -1, -1))
        events = compile_ssmc(fixture)
        assert [(event.t, event.action, event.lane) for event in events] == [(1., 'down', 3.), (1.01, 'up', 3.)]
        report['checks']['ssm'] = {'helper': str(DEFAULT_HELPER), 'generated_events': len(events)}
        fixture.unlink()

        title_seed = Path(sys._MEIPASS) / 'presets/cn/coop_titles'
        if title_seed.is_dir():
            from coop_title_templates import CoopTitleTemplates
            title_files = list(title_seed.glob('*.png'))
            title_templates = CoopTitleTemplates(title_seed)
            assert title_files and len(title_templates.by_title) == len(title_files)
            for title_file in title_files:
                with Image.open(title_file) as title_image:
                    assert title_image.mode == 'L'
                    assert set(title_image.info) == {'bandori_title_key'}
                    assert 4 <= title_image.width <= 462 and 8 <= title_image.height <= 33
            report['checks']['coop_title_templates'] = {
                'bundled_title_count': len(title_templates.by_title),
                'grayscale_title_strips_only': True, 'user_templates_loaded': False}

        from early_sync import BUILTIN_PRESET, load_builtin_reference
        from engine import Options
        calibration = json.loads(BUILTIN_PRESET.read_text(encoding='utf-8'))['calibration']
        parameters = calibration['parameters']
        options = Options(song=789, diff='expert', region='cn', profile='AP',
            **{key:value for key,value in parameters.items() if key not in
               ('song','difficulty_code','region_code','profile_code')})
        reference = load_builtin_reference(options, frame_size=(1280,720), backend='minitouch', refresh_hz=120)
        assert reference is not None and reference.run_count == 3
        report['checks']['calibration'] = {'reference_loaded': True, 'run_count': reference.run_count,
                                           'samples': reference.samples}

        import optimizer_official as optimizer
        public_seed = Path(sys._MEIPASS) / 'runtime_assets/public-library.json'
        if public_seed.is_file():
            import subprocess
            node = optimizer._node()
            run = subprocess.run([str(node), '-e', 'process.stdout.write(String([1,2,3].reduce((a,b)=>a+b,0)))'],
                capture_output=True, timeout=15, check=True,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            assert run.stdout == b'6'
            assert not (Path(sys._MEIPASS) / 'runtime_assets/optimizer/ToolSongOptimizer.83867b14.js').exists()
            report['checks']['optimizer'] = {'node': str(node), 'node_execution': True,
                'website_bundle_included': False, 'actual_optimizer_calculation_tested': False,
                'reason': 'Public build acquires website resources on explicit user request'}
            report['passed'] = True
            output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            os._exit(0)
        chart = [{'type': 'BPM', 'bpm': 120, 'beat': 0}]
        chart += [{'type': 'Single', 'lane': index % 7, 'beat': 8 + index * 24, 'skill': True} for index in range(6)]
        cache = output.parent / 'optimizer-cache'
        result = optimizer.calculate(dict(song_id=1, difficulty='expert', song_level=20, total_power=250000,
                    server='JP', team=[dict(card_id=card, skill_level=5) for card in (4, 8, 12, 16, 20)],
                    skill_order_slots=[3,2,4,1,5], chart=chart,
                    ranges={kind:[0,0] for kind in ('tap','flick','directionalFlick','longStart','longEnd','longFlick','slideStart','slideTick','slideEnd','slideFlick')}),
                    cache, download=False)
        assert result['expected_notes'] == 6
        assert result['score'] == result['baseline_score'] and result['score'] > 0
        report['checks']['optimizer'] = {'node': optimizer._node(), 'synthetic_notes': result['expected_notes'],
                                         'score': result['score'], 'download': False}
        report['passed'] = True
    except BaseException:
        status = 1
        report['passed'] = False
        report['error'] = traceback.format_exc()
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    os._exit(status)
