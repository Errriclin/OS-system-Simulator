import hashlib
from pathlib import Path
import random
import tempfile
import unittest
from api import Core


class IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='os_lab_')
        self.path = Path(self.tmp.name) / '模拟磁盘'
        self.core = Core(self.path)

    def tearDown(self):
        self.core.close()
        self.tmp.cleanup()

    def finish(self, maximum=3000):
        for _ in range(maximum):
            s = self.core.snapshot()['sim']
            if not s['processes'] and not s['pending']:
                return s
            self.core.step()
        self.fail('Simulation did not finish within bounded tick budget')

    def test_disk_size_and_seed(self):
        s = self.core.snapshot()
        self.assertEqual(self.path.stat().st_size, 16384)
        self.assertEqual(len(s['fs']['blocks']), 256)
        entries = s['fs']['entries']
        self.assertGreaterEqual(sum(e['directory'] for e in entries), 5)
        self.assertGreaterEqual(sum(not e['directory'] for e in entries), 15)
        self.assertGreaterEqual(sum(e['path'].endswith('.e') for e in entries), 10)
        self.assertEqual(len(s['sim']['devices']), 8)
        self.assertEqual(s['sim']['free_pcb'], 10)
        self.core.check()

    def test_execution_uses_loaded_memory_snapshot(self):
        self.core.cmd('create /snp.e', 'x=10\nx++\n!A2\nx--\nend')
        self.core.cmd('run /snp.e')
        self.core.cmd('write /snp.e', 'x=99\nend')
        self.core.cmd('delete /snp.e')
        result = self.finish()['results'][-1]
        self.assertEqual(result['x'], 10)
        self.assertEqual(result['reason'], 'completed')

    def test_persistence_utf8_and_literal_hash(self):
        content = '中文操作系统\n# 是普通字符，不是结束符。\n' * 8
        self.core.cmd('create /txt.t', content)
        self.core.reset()
        self.assertEqual(self.core.read('/txt.t'), content)
        self.core.close()
        self.core = Core(self.path)
        self.assertEqual(self.core.read('/txt.t'), content)
        self.assertEqual(self.core.snapshot()['sim']['clock'], 0)

    def test_long_program_crosses_blocks_but_memory_exact(self):
        source = 'x=1\n' + 'x++\n' * 68 + 'end'
        self.core.cmd('create /lng.e', source)
        self.core.cmd('run /lng.e')
        s = self.core.snapshot()
        p = s['sim']['processes'][0]
        self.assertEqual(p['size'], 70)
        blocks = [b for b in s['fs']['blocks'] if b['owner'] == '/lng.e']
        self.assertEqual(len(blocks), 2)
        self.assertEqual(self.finish()['results'][-1]['x'], 69)

    def test_seeded_random_reproducible(self):
        self.core.reset(123)
        self.core.auto(True, 123)
        first = [self.core.step()['sim'] for _ in range(100)]
        self.core.reset(123)
        self.core.auto(True, 123)
        second = [self.core.step()['sim'] for _ in range(100)]
        self.assertEqual(first, second)

    def test_format_rejects_live_process_then_reset_preserves_disk(self):
        self.core.cmd('create /fmt.e', 'x=8\n!B9\nend')
        self.core.cmd('run /fmt.e')
        before = hashlib.sha256(self.path.read_bytes()).digest()
        with self.assertRaises(RuntimeError):
            self.core.cmd('format')
        self.assertEqual(before, hashlib.sha256(self.path.read_bytes()).digest())
        self.core.reset()
        self.assertIn('x=8', self.core.read('/fmt.e'))
        self.core.cmd('format')
        with self.assertRaises(RuntimeError):
            self.core.read('/fmt.e')
        self.core.check()

    def test_rejected_source_keeps_original_disk_bytes(self):
        self.core.cmd('create /bad.e', 'x=8\nend')
        for bad in ['x=256\nend', '!D2\nend', '!A0\nend', 'x++', 'end\nx++', 'x=?\nend']:
            before = self.path.read_bytes()
            with self.assertRaises(RuntimeError):
                self.core.cmd('write /bad.e', bad)
            self.assertEqual(before, self.path.read_bytes())

    def test_resource_pressure_and_recovery(self):
        self.core.cmd('create /big.e', 'x=0\n' + 'x++\n'*180 + '!C2\nend')
        for _ in range(14):
            self.core.cmd('run /big.e')
        s = self.core.snapshot()['sim']
        self.assertTrue(s['pending'])
        self.assertLessEqual(len(s['processes']), 10)
        s = self.finish(5000)
        self.assertEqual(len(s['results']), 14)
        self.assertEqual(s['free_pcb'], 10)
        self.assertEqual(s['memory'], [{'start': 0, 'size': 512, 'pid': 0}])

    def test_mixed_random_stress_preserves_invariants(self):
        r = random.Random(90210)
        programs = [e['path'] for e in self.core.snapshot()['fs']['entries'] if e['path'].endswith('.e')]
        for _ in range(800):
            if r.randrange(8) == 0:
                try:
                    self.core.cmd('run ' + r.choice(programs))
                except RuntimeError as exc:
                    self.assertTrue(any(x in str(exc).lower() for x in ('pending','queue','full','limit')))
            self.core.step()
        self.finish(7000)
        self.core.check()

    def test_snapshot_handles_long_paths_and_saturated_history(self):
        # A legal near-full disk plus bounded runtime histories used to exceed
        # the 256 KiB snapshot buffer and return only an error object to the GUI.
        parent = '/usr'
        for _ in range(120):
            parent += '/d'
            self.core.cmd('mkdir ' + parent)
        for i in range(90):
            self.core.cmd(f'create {parent}/a{i:02d}.e', 'end')
        program = parent + '/a00.e'
        self.assertEqual(len(program), 250)
        for _ in range(128):
            self.core.cmd('run ' + program)
            self.core.step()
        for _ in range(74):
            self.core.cmd('run ' + program)
        for _ in range(100):
            self.core.cmd(f'copy {program} {parent}/cpy.e')
            self.core.cmd('delete ' + parent + '/cpy.e')
        self.core.check()
        raw = self.core.raw.os_get_snapshot()
        self.assertGreater(len(raw), 262144)
        state = self.core.snapshot()
        self.assertEqual(state['error'], '')
        self.assertEqual(len(state['fs']['blocks']), 256)
        self.assertEqual(len(state['fs']['entries']), 230)
        self.assertEqual(len(state['sim']['results']), 128)
        self.assertEqual(len(state['sim']['processes']), 10)
        self.assertEqual(len(state['sim']['pending']), 64)
        self.assertEqual(len(state['logs']), 256)


if __name__ == '__main__':
    unittest.main()
