"""Behavioral tests against the actual C DLL (no Python simulation model)."""
import tempfile
import unittest
from pathlib import Path

from api import Core


class SimulatorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='os_sim_test_')
        self.core = Core(Path(self.temp.name) / 'disk')
        self.core.cmd('mkdir /tst')

    def tearDown(self):
        self.core.close()
        self.temp.cleanup()

    def program(self, name, source):
        path = '/tst/' + name + '.e'
        self.core.cmd('create ' + path, source)
        return path

    def run_program(self, path):
        self.core.cmd('run ' + path)

    def sim(self):
        return self.core.snapshot()['sim']

    def finish(self, limit=5000):
        for _ in range(limit):
            s = self.sim()
            if s['free_pcb'] == 10 and not s['pending']:
                self.core.check()
                return s
            self.core.step()
        self.fail('Simulation failed to drain within test limit')

    def test_empty_idle_advances_clock_without_allocating_resources(self):
        s = self.core.step(7)['sim']
        self.assertEqual(s['clock'], 7)
        self.assertEqual(s['cpu']['pid'], 0)
        self.assertEqual(s['free_pcb'], 10)
        self.assertEqual(s['memory'], [{'start': 0, 'size': 512, 'pid': 0}])

    def test_assignment_wraparound_and_end_release(self):
        self.run_program(self.program('dec', 'x=0\nx--\nend'))
        self.run_program(self.program('inc', 'x=99\n' + 'x++\n' * 157 + 'end'))
        s = self.finish()
        self.assertEqual([r['x'] for r in s['results']], [255, 0])
        self.assertEqual(s['free_pcb'], 10)
        self.assertEqual(s['memory'], [{'start': 0, 'size': 512, 'pid': 0}])

    def test_quantum_exactly_six_and_context_preserved(self):
        path = self.program('rr', 'x=10\n' + 'x++\n' * 7 + 'end')
        self.run_program(path)
        self.run_program(path)
        s = self.core.step(6)['sim']
        self.assertEqual(s['clock'], 6)
        self.assertEqual(s['cpu']['pid'], 2)
        self.assertEqual(s['cpu']['pc'], 0)
        self.assertEqual(s['cpu']['remaining'], 6)
        self.assertEqual(s['ready'], [1])
        first = next(p for p in s['processes'] if p['pid'] == 1)
        self.assertEqual((first['pc'], first['ax']), (6, 15))
        s = self.finish()
        self.assertEqual([r['x'] for r in s['results']], [17, 17])
        self.assertEqual(s['clock'], 18)

    def test_end_on_sixth_instruction_does_not_resurrect_pcb(self):
        self.run_program(self.program('end', 'x=1\n' + 'x++\n' * 4 + 'end'))
        s = self.core.step(6)['sim']
        self.assertEqual(s['results'][0]['tick'], 6)
        self.assertEqual(s['results'][0]['x'], 5)
        self.assertEqual(s['free_pcb'], 10)
        self.assertEqual(s['ready'], [])
        self.assertEqual(s['processes'], [])
        self.core.step(3)
        self.assertEqual(len(self.sim()['results']), 1)

    def test_io_one_unit_begins_after_request_and_runs_during_idle(self):
        self.run_program(self.program('io', '!A1\nx=7\nend'))
        s = self.core.step()['sim']
        self.assertEqual(s['clock'], 1)
        self.assertEqual(s['cpu']['pid'], 0)
        self.assertEqual(s['devices'][0]['remaining'], 1)
        self.assertEqual(s['blocked'], [1])
        s = self.core.step()['sim']
        self.assertEqual(s['clock'], 2)
        self.assertEqual(s['devices'][0]['pid'], 0)
        self.assertEqual(s['cpu']['pid'], 1)
        self.assertEqual(s['cpu']['pc'], 1)
        self.assertEqual(s['cpu']['ax'], 0)  # No instruction in the idle service unit.
        s = self.finish()
        self.assertEqual((s['results'][0]['x'], s['results'][0]['tick']), (7, 4))

    def test_device_contention_fifo_reassignment_stays_blocked(self):
        path = self.program('dev', '!A3\nend')
        for _ in range(3):
            self.run_program(path)
        s = self.core.step(3)['sim']
        self.assertEqual(s['devices'][0]['waiting'], [3])
        third = next(p for p in s['processes'] if p['pid'] == 3)
        self.assertEqual(third['reason'], 'waiting A')
        s = self.core.step()['sim']
        self.assertEqual(s['devices'][0]['pid'], 3)
        self.assertEqual(s['devices'][0]['remaining'], 3)
        third = next(p for p in s['processes'] if p['pid'] == 3)
        self.assertEqual(third['state'], 'blocked')
        self.assertEqual(third['reason'], 'I/O A1')
        self.assertNotIn(3, s['ready'])
        s = self.finish()
        self.assertEqual([r['pid'] for r in s['results']], [1, 2, 3])

    def test_simultaneous_device_completions_not_lost(self):
        self.run_program(self.program('a', '!A2\nend'))
        self.run_program(self.program('b', '!B1\nend'))
        snap = self.core.step(3)
        s = snap['sim']
        self.assertEqual(s['blocked'], [])
        self.assertEqual(s['cpu']['pid'], 1)
        self.assertEqual(s['ready'], [2])
        self.assertTrue(any('2 completions' in e['message'] for e in snap['logs']))
        self.assertEqual(len(self.finish()['results']), 2)

    def test_same_type_simultaneous_completions_assign_two_waiters_fifo(self):
        self.run_program(self.program('a1', '!A3\nend'))
        self.run_program(self.program('a2', '!A2\nend'))
        long_io = self.program('aw', '!A9\nend')
        self.run_program(long_io)
        self.run_program(long_io)
        snap = self.core.step(4)
        s = snap['sim']
        self.assertEqual([(d['pid'], d['remaining']) for d in s['devices'][:2]], [(3, 9), (4, 9)])
        self.assertEqual(s['blocked'], [3, 4])
        self.assertEqual(s['cpu']['pid'], 1)
        self.assertEqual(s['ready'], [2])
        self.assertTrue(all(not d['waiting'] for d in s['devices'][:2]))
        self.assertTrue(any('2 completions' in e['message'] for e in snap['logs']))
        self.assertEqual([r['pid'] for r in self.finish()['results']], [1, 2, 3, 4])

    def test_io_on_sixth_instruction_dominates_slice_expiry(self):
        self.run_program(self.program('six', 'x=1\n' + 'x++\n' * 4 + '!A1\nend'))
        self.run_program(self.program('oth', 'x=2\nx++\nend'))
        s = self.core.step(6)['sim']
        self.assertEqual(s['blocked'], [1])
        self.assertEqual(s['cpu']['pid'], 2)
        self.assertNotIn(1, s['ready'])
        self.assertEqual(self.finish()['results'][-1]['x'], 5)

    def test_exact_byte_allocation_fragmentation_and_coalescing(self):
        small = self.program('sml', 'x=4\n' * 149 + 'end')
        large = self.program('big', 'x=9\n' * 179 + 'end')
        for _ in range(3):
            self.run_program(small)
        self.run_program(large)
        s = self.sim()
        self.assertEqual([m['size'] for m in s['memory']], [150, 150, 150, 62])
        self.assertEqual(len(s['pending']), 1)
        while len(self.sim()['results']) < 1:
            self.core.step()
        s = self.sim()
        self.assertEqual(len(s['pending']), 1)  # 150 + 62 free, but not contiguous.
        while len(self.sim()['results']) < 2:
            self.core.step()
        s = self.sim()
        self.assertEqual(s['pending'], [])
        fourth = next(p for p in s['processes'] if p['pid'] == 4)
        self.assertEqual((fourth['base'], fourth['size']), (0, 180))
        self.assertEqual(self.finish()['memory'], [{'start': 0, 'size': 512, 'pid': 0}])

    def test_ten_pcb_limit_and_external_admission_queue(self):
        path = self.program('pcb', '!A9\nend')
        for _ in range(11):
            self.run_program(path)
        s = self.sim()
        self.assertEqual(len(s['processes']), 10)
        self.assertEqual(s['free_pcb'], 0)
        self.assertEqual(s['pending'][0]['reason'], 'pcb')
        self.assertEqual(len(self.finish()['results']), 11)

    def test_pending_admission_is_fifo_even_when_later_job_fits(self):
        self.run_program(self.program('fst', 'x=1\n' * 399 + 'end'))
        self.run_program(self.program('sec', 'x=2\n' * 199 + 'end'))
        self.run_program(self.program('trd', 'x=3\n' * 9 + 'end'))
        s = self.sim()
        self.assertEqual(len(s['processes']), 1)
        self.assertEqual([p['path'] for p in s['pending']], ['/tst/sec.e', '/tst/trd.e'])
        s = self.core.step(400)['sim']
        self.assertEqual(s['pending'], [])
        self.assertEqual([(p['pid'], p['path']) for p in s['processes']], [(2, '/tst/sec.e'), (3, '/tst/trd.e')])
        self.assertEqual(len(self.finish()['results']), 3)

    def test_pending_queue_capacity_is_bounded_and_failure_preserves_state(self):
        path = self.program('lim', 'end')
        for _ in range(74):
            self.run_program(path)
        self.assertEqual(len(self.sim()['pending']), 64)
        before = self.sim()
        with self.assertRaisesRegex(RuntimeError, 'queue is full'):
            self.run_program(path)
        self.assertEqual(self.sim(), before)
        self.assertEqual(len(self.finish()['results']), 74)

    def test_running_and_pending_program_snapshots_survive_edit_delete(self):
        path = self.program('snp', 'x=4\n' * 255 + 'end')
        for _ in range(3):
            self.run_program(path)
        self.assertEqual(len(self.sim()['pending']), 1)
        self.core.cmd('write ' + path, 'x=9\nend')
        self.core.cmd('delete ' + path)
        s = self.finish()
        self.assertEqual([r['x'] for r in s['results']], [4, 4, 4])
        self.assertEqual(s['clock'], 768)

    def test_reject_program_larger_than_user_memory_without_allocations(self):
        path = self.program('ovr', 'x=1\n' * 512 + 'end')
        with self.assertRaisesRegex(RuntimeError, '1..512'):
            self.run_program(path)
        s = self.sim()
        self.assertEqual(s['processes'], [])
        self.assertEqual(s['pending'], [])
        self.assertEqual(s['free_pcb'], 10)
        self.core.check()

    def test_seed_replays_arrivals_and_state_including_idle(self):
        def trace():
            self.core.reset(12345)
            self.core.auto(True, 12345)
            return [self.core.step()['sim'] for _ in range(120)]
        first = trace()
        self.assertTrue(first[0]['processes'])  # Automatic arrival from idle.
        second = trace()
        self.assertEqual(first, second)
        self.core.auto(False, 12345)
        self.finish()

    def test_reset_releases_every_runtime_resource_and_preserves_disk(self):
        path = self.program('rst', 'x=3\n!C9\nend')
        self.run_program(path)
        self.core.step(2)
        text = self.core.read(path)
        self.core.reset(99)
        s = self.sim()
        self.assertEqual(s['clock'], 0)
        self.assertEqual(s['seed'], 99)
        self.assertEqual(s['free_pcb'], 10)
        self.assertFalse(s['auto'])
        self.assertEqual(s['results'], [])
        self.assertTrue(all(d['pid'] == 0 for d in s['devices']))
        self.assertEqual(self.core.read(path), text)
        self.core.check()


if __name__ == '__main__':
    unittest.main()
