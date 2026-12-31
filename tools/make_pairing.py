"""Prepare RustDesk's official clipboard string and QR payload locally, never passwords."""
import base64
import json
from pathlib import Path
import tomllib

from PIL import Image
from reportlab.graphics.barcode.qrencoder import QRCode, QRErrorCorrectLevel

folder = Path(__file__).resolve().parents[1] / '配对资料'


def main():
    rd = json.loads((folder / 'RustDesk.json').read_text(encoding='utf-8-sig'))
    assert set(rd) == {'host', 'relay', 'api', 'key'}
    assert rd['host'] and rd['relay'] == rd['host'] and not rd['api']
    assert len(base64.b64decode(rd['key'], validate=True)) == 32
    nets = []
    for name, tail in [('Windows', 11), ('Mac', 12), ('Android', 13)]:
        cfg = tomllib.loads((folder / (name + '.toml')).read_text(encoding='utf-8-sig'))
        assert cfg['ipv4'] == f'10.203.85.{tail}/24'
        assert all(cfg['flags'][key] for key in ('p2p_only', 'disable_relay_data', 'enable_encryption', 'private_mode', 'disable_upnp'))
        assert not cfg['flags']['enable_exit_node']
        assert cfg['secure_mode']['enabled'] and not cfg.get('proxy_network')
        assert {p['uri'] for p in cfg['peer']} == {proto + '://' + rd['host'] + ':11010' for proto in ('udp', 'tcp')}
        assert len({p['peer_public_key'] for p in cfg['peer']}) == 1
        assert len(base64.b64decode(cfg['peer'][0]['peer_public_key'], validate=True)) == 32
        assert len(cfg['network_identity']['network_secret']) >= 40
        nets.append((cfg['network_identity'], cfg['peer']))
    assert nets[0] == nets[1] == nets[2]
    text = json.dumps({key: rd[key] for key in ('host', 'relay', 'api', 'key')}, separators=(',', ':'))
    encoded = base64.urlsafe_b64encode(text.encode('ascii')).decode('ascii')[::-1]
    assert json.loads(base64.urlsafe_b64decode(encoded[::-1])) == rd
    (folder / 'RustDesk导入.txt').write_text(encoded, encoding='ascii')
    data = 'config=' + encoded
    code = QRCode(None, QRErrorCorrectLevel.M)
    code.addData(data)
    code.make()
    count = code.getModuleCount()
    size = count + 8
    img = Image.new('1', (size, size), 1)
    for r in range(count):
        for c in range(count):
            if code.isDark(r, c):
                img.putpixel((c + 4, r + 4), 0)
    destination = folder / 'RustDesk服务器二维码.png'
    img.resize((size * 12, size * 12), Image.Resampling.NEAREST).save(destination, format='PNG')
    with Image.open(destination) as check:
        assert check.size == (size * 12, size * 12)
        check.verify()
    print('PASS distinct private addresses, same pinned discovery node, P2P-only, RustDesk import string and QR data (no login credentials)')


if __name__ == '__main__':
    main()
