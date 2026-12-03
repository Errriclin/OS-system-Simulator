"""Filesystem acceptance tests against the real C DLL and on-disk bytes."""
import tempfile
import unittest
import subprocess
import sys
from pathlib import Path

from api import Core


class FileSystemTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='os_fs_')
        self.disk = Path(self.tmp.name) / '模拟磁盘.disk'
        self.c = Core(self.disk)

    def tearDown(self):
        self.c.close()
        self.tmp.cleanup()

    def entries(self):
        return {entry['path']: entry for entry in self.c.snapshot()['fs']['entries']}

    def fat(self):
        data = self.disk.read_bytes()
        return b''.join(data[b * 64:(b + 1) * 64] for b in (0, 1, 3, 4))

    def blocks(self, path):
        entry = self.entries()[path]
        fat = self.fat()
        found = [entry['start']]
        while fat[found[-1]] != 1:
            found.append(fat[found[-1]])
            self.assertLessEqual(len(found), 251)
        return found

    def reject_unchanged(self, command, payload=''):
        before = self.disk.read_bytes()
        with self.assertRaises(RuntimeError):
            self.c.cmd(command, payload)
        self.assertEqual(before, self.disk.read_bytes())
        self.c.check()

    def test_seed_geometry_and_binary_directory_entries(self):
        data = self.disk.read_bytes()
        self.assertEqual(len(data), 256 * 64)
        self.assertEqual(self.fat()[:5], bytes([2]) * 5)
        entries = self.entries()
        self.assertEqual(sum(e['directory'] for e in entries.values()), 5)
        self.assertEqual(sum(not e['directory'] for e in entries.values()), 15)
        self.assertEqual(sum(p.endswith('.e') for p in entries), 10)
        # First root entry is exactly eight bytes: bin, no extension, directory.
        root = data[2 * 64:3 * 64]
        self.assertEqual(root[:5], b'bin\x00\x08')
        self.assertEqual(int.from_bytes(root[6:8], 'little'), 128)
        self.assertEqual(len(self.blocks('/bin')), 2)
        self.c.check()

    def test_empty_file_owns_exclusive_block(self):
        before = self.c.snapshot()['fs']['free_blocks']
        self.c.cmd('create /tmp/emp.t')
        self.c.cmd('create /tmp/two.t')
        self.assertEqual(self.read_empty('/tmp/emp.t'), '')
        self.assertNotEqual(self.entries()['/tmp/emp.t']['start'], self.entries()['/tmp/two.t']['start'])
        self.assertEqual(self.c.snapshot()['fs']['free_blocks'], before - 2)
        self.c.cmd('delete /tmp/emp.t')
        self.assertEqual(self.c.snapshot()['fs']['free_blocks'], before - 1)

    def read_empty(self, path):
        self.assertEqual(self.entries()[path]['size'], 0)
        self.assertEqual(len(self.blocks(path)), 1)
        return self.c.read(path)

    def test_utf8_hash_character_and_persistence(self):
        text = '操作系统 # UTF-8 文件内容\n' * 12
        self.c.cmd('create /doc/cn.t', text)
        self.assertEqual(self.entries()['/doc/cn.t']['size'], len(text.encode('utf-8')))
        self.assertEqual(self.c.read('/doc/cn.t'), text)
        self.c.close()
        self.c = Core(self.disk)
        self.assertEqual(self.c.read('/doc/cn.t'), text)
        self.c.check()

    def test_executable_one_byte_and_multi_block(self):
        source = 'x=99\n' + 'x++\n' * 63 + 'end\n'
        self.c.cmd('create /lab/big.e', source)
        e = self.entries()['/lab/big.e']
        self.assertEqual(e['size'], 65)
        self.assertEqual(len(self.blocks('/lab/big.e')), 2)
        raw = self.disk.read_bytes()
        block_list = self.blocks('/lab/big.e')
        stored = b''.join(raw[b * 64:(b + 1) * 64] for b in block_list)[:65]
        self.assertEqual(stored, bytes([99] + [100] * 63 + [102]))
        self.assertEqual(self.c.read('/lab/big.e'), source)

    def test_compiler_error_keeps_previous_contents(self):
        self.c.cmd('create /lab/val.e', 'x=12\n!A9\nx--\nend\n')
        for bad in ('x=100\nend', '!A0\nend', '!D1\nend', 'x++', 'end\nx++', '', 'x=1;end'):
            self.reject_unchanged('write /lab/val.e', bad)
        self.assertEqual(self.c.read('/lab/val.e'), 'x=12\n!A9\nx--\nend\n')
        self.reject_unchanged('create /lab/bad.e/', 'not bytecode')
        self.c.cmd('create /lab/ok.e\\', 'x=1\nend')
        self.assertEqual(self.c.read('/lab/ok.e/'), 'x=1\nend\n')

    def test_compile_all_io_and_blank_lines(self):
        source = '\n x=0 \r\n' + ''.join(f'!{d}{t}\n' for d in 'ABC' for t in range(1, 10)) + 'x++\nx--\nend\n\n'
        self.c.cmd('create /lab/all.e', source)
        self.assertEqual(self.entries()['/lab/all.e']['size'], 31)
        self.assertEqual(self.c.read('/lab/all.e').splitlines()[1:28], [f'!{d}{t}' for d in 'ABC' for t in range(1, 10)])

    def test_root_capacity_and_subdirectory_expansion(self):
        for name in ('one', 'two', 'thr'):
            self.c.cmd(f'mkdir /{name}')
        self.reject_unchanged('mkdir /fou')
        for i in range(20):
            self.c.cmd(f'create /usr/a{i:02}.t', str(i))
        self.assertEqual(len(self.blocks('/usr')), 3)
        for i in range(20):
            self.assertEqual(self.c.read(f'/usr/a{i:02}.t'), str(i))
        self.c.check()

    def test_paths_and_nonempty_directory_errors(self):
        for command in ('mkdir /long', 'mkdir /a.b', 'create /doc/abcd.t', 'create /doc/a.txt',
                        'create relative.t', 'create /none/a.t', 'mkdir /bin', 'rmdir /bin',
                        'delete /bin', 'rmdir /', 'create /doc/中文.t'):
            self.reject_unchanged(command)
        self.c.cmd('mkdir /usr/new')
        self.c.cmd('create \\usr\\new\\a.t', 'absolute')
        self.assertEqual(self.c.read('/usr/new/a.t'), 'absolute')
        self.c.cmd('delete /usr/new/a.t')
        self.c.cmd('rmdir /usr/new')

    def test_readonly_write_and_delete_protection(self):
        self.c.cmd('create /tmp/ro.t', 'protected')
        self.c.cmd('change /tmp/ro.t ro')
        self.reject_unchanged('write /tmp/ro.t', 'replacement')
        self.reject_unchanged('delete /tmp/ro.t')
        self.c.cmd('copy /tmp/ro.t /usr/cop.t')
        self.assertEqual(self.c.read('/usr/cop.t'), 'protected')
        self.c.cmd('change /tmp/ro.t rw')
        self.c.cmd('delete /tmp/ro.t')

    def test_copy_independence_and_type_preservation(self):
        self.c.cmd('copy /bin/p01.e /usr/cpy.e')
        self.assertEqual(self.c.read('/usr/cpy.e'), self.c.read('/bin/p01.e'))
        self.assertNotEqual(self.entries()['/usr/cpy.e']['start'], self.entries()['/bin/p01.e']['start'])
        self.c.cmd('write /bin/p01.e', 'x=99\nend\n')
        self.assertNotEqual(self.c.read('/usr/cpy.e'), self.c.read('/bin/p01.e'))
        self.reject_unchanged('copy /usr/cpy.e /usr/cpy.t')
        self.reject_unchanged('copy /doc/fmt.t /usr/cpy.e')

    def test_disk_full_rolls_back_and_shrink_reclaims(self):
        free = self.c.snapshot()['fs']['free_blocks']
        # Fails after attempting allocations; transaction must undo data and FAT.
        self.reject_unchanged('create /tmp/ful.t', 'Z' * ((free + 1) * 64))
        self.c.cmd('create /tmp/ful.t', 'X' * (free * 64))
        self.assertEqual(self.c.snapshot()['fs']['free_blocks'], 0)
        self.reject_unchanged('create /tmp/err.t', 'x')
        self.reject_unchanged('write /doc/fmt.t', 'Q' * 600)
        self.c.cmd('write /tmp/ful.t', 'small')
        self.assertEqual(self.c.snapshot()['fs']['free_blocks'], free - 1)
        self.assertEqual(self.c.read('/tmp/ful.t'), 'small')
        self.c.cmd('delete /tmp/ful.t')
        self.assertEqual(self.c.snapshot()['fs']['free_blocks'], free)

    def test_fat_can_reference_block_255(self):
        free = self.c.snapshot()['fs']['free_blocks']
        self.c.cmd('create /tmp/max.t', 'M' * (free * 64))
        self.assertIn(255, self.blocks('/tmp/max.t'))
        self.assertEqual(self.fat()[255], 1)
        self.c.close()
        self.c = Core(self.disk)
        self.assertEqual(len(self.c.read('/tmp/max.t')), free * 64)
        self.c.check()

    def test_deep_tree(self):
        path = '/usr'
        for _ in range(60):
            path += '/d'
            self.c.cmd('mkdir ' + path)
        self.c.cmd('create ' + path + '/a.t', 'deep')
        self.c.close()
        self.c = Core(self.disk)
        self.assertEqual(self.c.read(path + '/a.t'), 'deep')
        self.c.check()

    def test_corrupt_existing_disk_rejected_without_modification(self):
        self.c.close()
        valid = self.disk.read_bytes()
        bad_disks = [b'bad disk', valid[:100]]
        bad = bytearray(valid)
        bad[0] = 0  # reserved FAT[0] must not be free
        bad_disks.append(bytes(bad))
        bad = bytearray(valid)
        bad[2 * 64 + 5] = 2  # directory cannot reference root as its data
        bad_disks.append(bytes(bad))
        for bad in bad_disks:
            self.disk.write_bytes(bad)
            with self.assertRaises(RuntimeError):
                Core(self.disk)
            self.assertEqual(self.disk.read_bytes(), bad)

    def test_second_process_cannot_open_active_disk(self):
        script = """import sys
from api import Core
try:
    c = Core(sys.argv[1])
except RuntimeError as e:
    print(e)
    sys.exit(0)
else:
    c.close()
    sys.exit(2)
"""
        result = subprocess.run([sys.executable, '-c', script, str(self.disk)],
                                cwd=Path(__file__).parent, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('in use', result.stdout)
        self.c.cmd('create /tmp/a.t', 'first owner still works')
        self.assertEqual(self.c.read('/tmp/a.t'), 'first owner still works')
        self.c.check()


if __name__ == '__main__':
    unittest.main()
