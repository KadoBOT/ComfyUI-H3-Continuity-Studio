import unittest
from tests.continuity_support import enable_comfy_cpu
enable_comfy_cpu()
from h3_continuity import story_writer


class StoryReceiptsTest(unittest.TestCase):
    def test_writer_jobs_poll_supports_request_id_attribution(self):
        jobs = story_writer.WriterJobs()
        job = story_writer.WriterJob('outline', project_id='p1', request_id='req-owned')
        job.state = 'done'
        job.result = {'title': 'Rain', 'timeline': {'version': 1, 'boxes': []}}
        jobs.jobs[job.id] = job

        by_id = jobs.poll(job.id)
        self.assertEqual(by_id['id'], job.id)
        self.assertEqual(by_id['request_id'], 'req-owned')

        by_req = jobs.poll('', request_id='req-owned')
        self.assertEqual(by_req['id'], job.id)
        self.assertEqual(by_req['request_id'], 'req-owned')
        self.assertEqual(by_req['result']['title'], 'Rain')

        self.assertIsNone(jobs.poll('', request_id='req-unrelated'))


if __name__ == '__main__':
    unittest.main()
