"""Build the portable catalog from public song facts rather than a local game installation."""
import hashlib
import json
from pathlib import Path

import requests


def download(url):
    response = requests.get(url, timeout=(10, 30))
    response.raise_for_status()
    return response.content


def write(folder, name, value):
    (folder / name).write_text(json.dumps(value, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')


def main():
    folder = Path(__file__).resolve().parent / 'public-seed'
    folder.mkdir(exist_ok=True)
    provenance = {}
    for kind, version in [('songs', 5), ('bands', 1)]:
        url = f'https://bestdori.com/api/{kind}/all.{version}.json'
        data = download(url)
        source = json.loads(data)
        projected = {}
        for key, entry in source.items():
            if not key.isdecimal() or not isinstance(entry, dict):
                raise ValueError('Unexpected public catalog format')
            if kind == 'bands':
                projected[key] = {'bandName': entry['bandName']}
            else:
                projected[key] = {field: entry[field] for field in ('bandId','musicTitle','jacketImage') if field in entry}
                projected[key]['difficulty'] = {level: {'playLevel': info['playLevel']} for level, info in entry['difficulty'].items() if 'playLevel' in info}
        write(folder, f'all.{version}.json', projected)
        provenance[kind] = {'url': url, 'source_sha256': hashlib.sha256(data).hexdigest(), 'entries': len(projected)}
    write(folder, 'public-library.json', {'version': 1, 'sources': provenance})
    print(provenance)


if __name__ == '__main__':
    main()
