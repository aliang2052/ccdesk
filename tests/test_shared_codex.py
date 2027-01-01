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

    def test_recover_only_explicitly_writable_failure(self):
        for direct,expected in [(True,'retry'),(False,'error'),(None,'error')]:
            self.rpc.side_effect = [{'data':['test']},{'thread':{'status':{'type':'systemError'},'canAcceptDirectInput':direct}}]
            with patch.object(codex,'query',return_value=[('t','failed','{"message":"out of credits"}')]):
                self.assertEqual(codex.shared_status('test'),expected)
                self.assertIn('额度不足',codex.failed_turn('test')['hint'])

    def test_no_retry_on_incomplete_state(self):
        for state in ['inProgress','completed','interrupted']:
            self.rpc.side_effect = [{'data':['test']},{'thread':{'status':{'type':'systemError'},'canAcceptDirectInput':True}}]
            with patch.object(codex,'query',return_value=[('t',state,None)]):
                self.assertEqual(codex.shared_status('test'),'error')

    def test_recovery_starts_one_turn_on_existing_thread(self):
        with patch.object(codex,'status',return_value='busy'):
            self.assertFalse(codex.shared_send('test','retry','hi',['/image.png']))
        self.rpc.assert_called_once()
        method,data=self.rpc.call_args.args
        self.assertEqual((method,data['threadId']),('turn/start','test'))
        self.assertEqual(data['input'][0]['path'],'/image.png')

    def test_stale_retry_cannot_send(self):
        with patch.object(s.term,'of',return_value=None),patch.object(codex,'shared_status',return_value='retry'),patch.object(codex,'failed_turn',return_value={'turn':'new'}):
            with self.assertRaisesRegex(s.Fail,'变化'):
                s.say_other('test','codex','hi',False,[],retry_turn='old')
        self.rpc.assert_not_called()

    def test_conflicting_writer_does_not_spawn(self):
        with patch.object(s.term,'of',return_value=None),patch.object(codex,'shared_status',return_value=None),patch.object(codex,'running',return_value={}),patch.object(codex,'writer_open',return_value=True),patch.object(s,'begin_other') as start,patch.object(s,'_cwd_override',return_value=None):
            with self.assertRaisesRegex(s.Fail,'占用'):
                s.say_other('test','codex','hi',False,[])
            start.assert_not_called()
        self.rpc.assert_not_called()
