import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from workstation_controls import changes


class LiveRouting(unittest.TestCase):
    def setUp(self):
        self.inputs = {'mic': 'Laptop microphone', 'dock-mic': 'Dock microphone'}
        self.outputs = {'speaker': 'Laptop speakers', 'dock-speaker': 'Dock speakers'}
        self.picks = {'input': 'dock-mic', 'output': 'dock-speaker'}

    def test_capture_not_open_does_not_block_playback(self):
        state = {'input': (self.inputs, 'mic', None, None),
                 'output': (self.outputs, 'speaker', {'index': 45}, 'speaker')}
        self.assertEqual(changes(state, self.picks),
                         [('output', 'move-sink-input', '45', 'speaker', 'dock-speaker')])

    def test_unplugged_output_does_not_block_capture(self):
        state = {'input': (self.inputs, 'mic', {'index': 32}, 'mic'),
                 'output': ({'speaker': 'Laptop speakers'}, 'speaker', {'index': 45}, 'speaker')}
        self.assertEqual(changes(state, self.picks),
                         [('input', 'move-source-output', '32', 'mic', 'dock-mic')])

    def test_offline_choices_never_become_live_moves(self):
        state = {'input': (self.inputs, 'mic', None, None),
                 'output': (self.outputs, 'speaker', None, None)}
        self.assertEqual(changes(state, self.picks), [])
