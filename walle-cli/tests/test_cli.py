#!/usr/bin/env python3
"""End-to-end CLI checks using a temporary signing key; no device required."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

PADDING = 0x42726577


def run(*args, ok=True):
    result = subprocess.run([str(arg) for arg in args], text=True, capture_output=True)
    if ok and result.returncode:
        raise AssertionError(result.stdout + result.stderr)
    return result


def signing_block(apk):
    data = apk.read_bytes()
    eocd = data.rfind(b"PK\x05\x06")
    cd = struct.unpack_from('<I', data, eocd + 16)[0]
    size = struct.unpack_from('<Q', data, cd - 24)[0] + 8
    start = cd - size
    assert data[cd - 16:cd] == b'APK Sig Block 42'
    assert struct.unpack_from('<Q', data, start)[0] == size - 8
    entries = {}
    pos = start + 8
    while pos < cd - 24:
        length, block_id = struct.unpack_from('<QI', data, pos)
        assert length >= 4 and pos + 8 + length <= cd - 24
        entries[block_id] = data[pos + 12:pos + 8 + length]
        pos += 8 + length
    assert pos == cd - 24
    return data, start, cd, entries


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--jar', type=Path, required=True)
    parser.add_argument('--apksigner', type=Path, required=True)
    parser.add_argument('--old-jar', type=Path, help='Optional: reproduce the 4133-byte block with the old 1.1.6 CLI')
    args = parser.parse_args()
    jar = args.jar.resolve()
    signer = args.apksigner.resolve()

    def cli(*command, **kwargs):
        return run('java', '-jar', jar, *command, **kwargs)

    def verify(apk):
        run(signer, 'verify', '--min-sdk-version', '24', apk)

    def check(apk, original):
        verify(apk)
        data, start, cd, entries = signing_block(apk)
        before, old_start, old_cd, old_entries = signing_block(original)
        assert (cd - start) % 4096 == 0
        assert data[:start] == before[:old_start]
        # Only the Signing Block and the EOCD central-directory offset may change.
        tail, old_tail = bytearray(data[cd:]), bytearray(before[old_cd:])
        for value in (tail, old_tail):
            offset = value.rfind(b'PK\x05\x06') + 16
            value[offset:offset + 4] = bytes(4)
        assert tail == old_tail
        for block_id, value in old_entries.items():
            if block_id not in (PADDING, 0x71777777):
                assert entries[block_id] == value

    with tempfile.TemporaryDirectory(prefix='walle-test-') as directory:
        root = Path(directory)
        manifest = root / 'AndroidManifest.xml'
        manifest.write_text('<manifest package="com.example.walle"><application/></manifest>')
        unsigned = root / 'unsigned.apk'
        run(signer.with_name('aapt2'), 'link', '--manifest', manifest, '-o', unsigned)
        key = root / 'test.p12'
        run('keytool', '-genkeypair', '-keystore', key, '-storepass', 'testpass',
            '-keypass', 'testpass', '-alias', 'test', '-dname', 'CN=WalleTest',
            '-keyalg', 'RSA', '-keysize', '2048', '-validity', '1')

        for v3 in ('false', 'true'):
            base = root / ('base-' + v3 + '.apk')
            run(signer, 'sign', '--ks', key, '--ks-pass', 'pass:testpass',
                '--min-sdk-version', '24', '--v1-signing-enabled', 'false',
                '--v2-signing-enabled', 'true', '--v3-signing-enabled', v3,
                '--v4-signing-enabled', 'false', '--verity-enabled', 'true',
                '--out', base, unsigned)
            verify(base)
            if args.old_jar and v3 == 'false':
                old = root / 'old.apk'
                run('java', '-jar', args.old_jar.resolve(), 'put', '-c', 'test_alpha1', base, old)
                failed = run(signer, 'verify', '--min-sdk-version', '24', old, ok=False)
                assert failed.returncode != 0 and 'page size: 4133' in failed.stderr
                print('PASS: old CLI reproduces 4133')

            channels = ['test_alpha', 'test_beta', 'test_gamma', 'test_delta']
            channel_file = root / 'channels.txt'
            channel_file.write_text('\n'.join(channels))
            output = root / ('channels-' + v3)
            cli('batch', '-f', channel_file, base, output)
            assert len(list(output.glob('*.apk'))) == len(channels)
            for channel in channels:
                apk = output / (base.stem + '_' + channel + '.apk')
                check(apk, base)
                assert cli('show', '-c', apk).stdout.strip().endswith(' : ' + channel)
                cli('put', '-c', 'updated', apk, apk)
                check(apk, base)
                assert cli('show', '-c', apk).stdout.strip().endswith(' : updated')
                cli('rm', apk)
                check(apk, base)
                assert 0x71777777 not in signing_block(apk)[3]

            # A valid aligned block need not contain a padding entry. Rename it to
            # an unknown entry without changing any signed content or ZIP offsets.
            exact = root / ('no-padding-' + v3 + '.apk')
            data, start, cd, entries = signing_block(base)
            assert PADDING in entries
            data = bytearray(data)
            pos = start + 8
            while pos < cd - 24:
                length, block_id = struct.unpack_from('<QI', data, pos)
                if block_id == PADDING:
                    struct.pack_into('<I', data, pos + 8, 0x12345678)
                pos += 8 + length
            exact.write_bytes(data)
            verify(exact)
            # Channel entry overhead is 26 bytes: JSON 14 + length/ID 12.
            for length in (10, 4059, 4069, 4070, 9000):
                edge = root / 'edge.apk'
                cli('put', '-c', 'x' * length, exact, edge)
                check(edge, exact)
                if length == 4070:
                    assert PADDING not in signing_block(edge)[3]
                cli('put', '-c', 'again', edge, edge)
                check(edge, exact)
                cli('rm', edge)
                check(edge, exact)
            print('PASS: verity v2' + (' + v3' if v3 == 'true' else '') + ', batch/update/remove/alignment boundaries')

        config = root / 'config.json'
        config.write_text(json.dumps({'channelInfoList': [{'channel': 'test'}]}))
        batch2 = root / 'batch2'
        cli('batch2', '-f', config, base, batch2)
        check(next(batch2.glob('*.apk')), base)
        invalid = root / 'invalid.apk'
        invalid.write_bytes(b'invalid APK')
        for command in [('put', '-c', 'test', invalid, root / 'bad.apk'),
                        ('batch', '-f', channel_file, invalid, root / 'bad-batch'),
                        ('batch2', '-f', config, invalid, root / 'bad-batch2'),
                        ('rm', invalid)]:
            assert cli(*command, ok=False).returncode != 0, command
        print('PASS: batch2 and nonzero exit on write failures')


if __name__ == '__main__':
    main()
