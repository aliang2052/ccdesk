import sys, unittest
from pathlib import Path
from unittest.mock import patch, Mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import server as s, codex


class SharedCodex(unittest.TestCase):
    def setUp(self):
        self.rpc = self.enterContext(patch.object(codex, 'ask_daemon'))
        self.enterContext(patch.object(codex, 'daemon', return_value='daemon'))
        self.enterContext(patch.object(codex, 'status', return_value='idle'))

    def test_not_loaded(self):
        self.rpc.return_value = {'data': []}
        self.assertIsNone(codex.shared_status('test'))
        self.assertEqual(self.rpc.call_count, 1)

    def test_waiting(self):
        self.rpc.side_effect = [{'data': [], 'nextCursor':'next'}, {'data':['test']},
            {'thread':{'status':{'type':'active','activeFlags':['waitingOnApproval']}}}]
        state = codex.shared_status('test')
        self.assertEqual(state,'waiting')
        with self.assertRaises(OSError):
            codex.shared_send('test', state, 'hi', [])
        self.assertEqual(self.rpc.call_count, 3)

    def test_queue_image(self):
        self.assertTrue(codex.shared_send('test','busy','hi',['/image.png']))
        method, data = self.rpc.call_args.args
        self.assertEqual(method,'thread/queue/add')
        self.assertEqual(data['input'][0],dict(type='localImage',path='/image.png'))

    def test_steer(self):
        self.rpc.return_value = {'data':[dict(id='turn1',status='inProgress')]}
        self.assertFalse(codex.shared_send('test','busy','hi',[],True))
        method, data = self.rpc.call_args.args
        self.assertEqual(method, 'turn/steer')
        self.assertEqual(data['expectedTurnId'],'turn1')

    def test_no_duplicate_on_timeout(self):
        t = Mock(opening=False)
        t.info.return_value = {'status':'idle'}
        with patch.object(s.term,'of',return_value=t), patch.object(codex,'shared_status',return_value='idle'):
            self.rpc.side_effect = TimeoutError()
            with self.assertRaises(s.Fail):
                s.say_other('test','codex','hi',False,[])
            t.say.assert_not_called()
            self.assertEqual(self.rpc.call_count,1)

    def test_disconnect(self):
        with patch.object(s.term,'of',return_value=None), patch.object(codex,'shared_status',return_value=None):
            with self.assertRaises(s.Fail):
                s.say_other('test','codex','hi',False,[],require_shared=True)
            self.rpc.assert_not_called()
