"""Exercise the shared desktop front end without online fixtures."""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

if sys.platform in ('win32', 'darwin'):
    from PySide6.QtCore import QCoreApplication, QEvent, QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent
    from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QPushButton, QTreeWidget

    from desktop_theme import configure
    from desktop_app import MainWindow


@unittest.skipUnless(sys.platform in ('win32', 'darwin'), 'Desktop release platforms')
class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        configure(cls.app)

    def setUp(self):
        self.window = MainWindow()
        self.window.show()
        self.local = self.window.views['local']
        self.links = self.window.views['links']

    def tearDown(self):
        self.window.hide()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def until(self, condition):
        end = time.monotonic() + 4
        while time.monotonic() < end:
            self.app.processEvents()
            if condition():
                return
            time.sleep(.015)
        self.fail('Desktop task did not finish')

    def test_links_are_the_default_and_local_defaults_are_independent(self):
        self.assertEqual(self.window.windowTitle(), 'DJ工作台')
        self.assertIs(self.window.stack.currentWidget(), self.links)
        self.assertEqual(self.links.format.currentText(), 'M4A')
        self.assertEqual(self.links.audio_quality.currentData(), 'best')
        self.assertNotEqual(self.local.output.text(), self.links.output.text())
        self.assertFalse(self.links.queue_panel.isVisible())
        self.window.tabs['local'].click()
        self.assertIs(self.window.stack.currentWidget(), self.local)
        self.assertFalse(self.local.queue_panel.isVisible())
        self.assertFalse(self.local.primary.isEnabled())
        self.assertEqual(self.local.format.currentText(), 'WAV')

    def test_file_picker_starts_in_the_input_directory_and_keeps_multi_select(self):
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / 'track.mflac'
            source.touch()
            self.local.input_directory = Path(work)
            with patch.object(QFileDialog, 'getOpenFileNames', return_value=([str(source)], '媒体文件')) as picker:
                self.local.add_files_button.click()
            self.assertEqual(picker.call_args.args[1:3], ('添加媒体文件', work))
            self.assertFalse(picker.call_args.kwargs['options'] & QFileDialog.Option.DontUseNativeDialog)
            self.assertTrue(picker.call_args.kwargs['options'] & QFileDialog.Option.HideNameFilterDetails)
            self.assertEqual(next(iter(self.local.tasks.values())).source, source.resolve())

    def test_dragged_file_runs_local_conversion(self):
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / 'queued.ncm'
            source.touch()
            self.window.tabs['local'].click()
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(source))])
            event = QDropEvent(QPointF(100, 120), Qt.DropAction.CopyAction,
                               mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
            self.local.dropEvent(event)
            self.assertTrue(event.isAccepted())
            target = Path(work) / 'output.wav'
            with patch('converter.convert', return_value={'output': str(target), 'warnings': []}) as convert:
                self.local.primary.click()
                self.until(lambda: not self.local.busy)
                self.assertEqual(convert.call_args.args[0], source.resolve())
                self.assertEqual(convert.call_args.args[2], 'WAV')
                self.assertNotIn('qq_keys', convert.call_args.kwargs)
            self.assertTrue(self.local.queue_panel.isVisible())
            self.assertFalse(self.links.tasks)
            self.assertEqual(next(iter(self.local.tasks.values())).state, '完成')

    def test_paste_and_video_uses_the_selected_quality(self):
        self.window.tabs['links'].click()
        self.links.video_button.click()
        self.links.video_quality.setCurrentIndex(self.links.video_quality.findData('720'))
        with patch('desktop_app.QApplication.clipboard') as clipboard, \
             patch('converter.download_audio', return_value={'output': 'clip.mp4', 'warnings': []}) as download:
            clipboard.return_value.text.return_value = 'https://youtu.be/fixture?si=share'
            self.links.paste.click()
            self.links.primary.click()
            self.until(lambda: not self.links.busy)
        self.assertEqual(download.call_args.args[0], 'https://www.youtube.com/watch?v=fixture')
        self.assertEqual(download.call_args.kwargs['media_kind'], 'video')
        self.assertEqual(download.call_args.kwargs['quality'], '720')
        self.assertNotIn('proxy', download.call_args.kwargs)
        self.assertNotIn('cookies', download.call_args.kwargs)
        self.assertFalse(self.links.format.isVisible())

    def test_options_can_apply_a_single_link_audio_format(self):
        self.window.tabs['links'].click()
        self.links.link.setPlainText('https://youtu.be/fixture')
        data = {'title': 'Fixture', 'formats': [{'format_id': 'aac-192', 'acodec': 'aac', 'abr': 192}]}
        with patch('desktop_app.inspect_source', return_value=data):
            self.links.inspect()
            self.until(lambda: not self.links.inspecting)
        dialog = next(item for item in self.links.findChildren(QDialog) if item.windowTitle() == '选择音源')
        sources = dialog.findChild(QTreeWidget)
        sources.setCurrentItem(sources.topLevelItem(1))
        dialog.findChild(QPushButton).click()
        with patch('converter.download_audio', return_value={'output': 'audio.m4a', 'warnings': []}) as download:
            self.links.primary.click()
            self.until(lambda: not self.links.busy)
        self.assertEqual(download.call_args.kwargs['quality'], 'format:aac-192')

    def test_failed_link_offers_a_manual_fallback_and_retries_only_the_selection(self):
        first = self.links.add_link('https://youtu.be/fixture?si=share')
        second = self.links.add_link('https://youtu.be/another')
        self.links.tree.setCurrentItem(self.links.items[first])
        self.links.update_controls()
        runs = [ValueError('平台要求登录验证'), {'output': 'video-audio.m4a', 'warnings': []}]
        with patch('desktop_app.QApplication.clipboard') as clipboard, \
             patch('converter.download_audio', side_effect=runs) as download, \
             patch('desktop_app.webbrowser.open', return_value=True) as browse:
            self.links.retry.click()
            self.until(lambda: not self.links.busy)
            self.assertEqual(self.links.tasks[first].state, '需要验证')
            self.assertEqual(self.links.tasks[second].state, '等待')
            browse.assert_not_called()
            self.assertTrue(self.links.fallback.isVisible())
            self.links.fallback.click()
            browse.assert_called_once_with('https://cobalt.tools/', new=2)
            clipboard.return_value.setText.assert_called_once_with('https://www.youtube.com/watch?v=fixture')
            self.links.retry.click()
            self.until(lambda: not self.links.busy)
        self.assertEqual(self.links.tasks[first].state, '完成')
        self.assertEqual(self.links.tasks[second].state, '等待')
        self.assertEqual(download.call_count, 2)

    def test_batch_direct_paste_deduplicates_and_continues_after_failure(self):
        self.links.link.setPlainText('分享 https://youtu.be/fixture?si=test，https://soundcloud.com/art/song\n'
                                     'https://youtube.com/watch?v=fixture\nnot a link\nmixcloud.com/art/set/')
        self.assertIn('重复 1', self.links.link_summary.text())
        self.assertIn('无法识别 1', self.links.link_summary.text())
        runs = [{'output': 'first.m4a'}, ValueError('fixture error'), {'output': 'last.m4a'}]
        with patch('converter.download_audio', side_effect=runs) as download:
            self.links.primary.click()
            self.until(lambda: not self.links.busy)
        self.assertEqual([call.args[0] for call in download.call_args_list], [
            'https://www.youtube.com/watch?v=fixture', 'https://soundcloud.com/art/song',
            'https://mixcloud.com/art/set/'])
        self.assertEqual([t.state for t in self.links.tasks.values()], ['完成', '失败', '完成'])

    def test_batch_append_remove_and_requeue(self):
        self.links.link.setPlainText('youtu.be/fixture')
        with patch('desktop_app.QApplication.clipboard') as clipboard:
            clipboard.return_value.text.return_value = 'youtu.be/two\nyoutu.be/fixture'
            self.links.paste.click()
        self.links.enqueue.click()
        self.assertEqual(len(self.links.tasks), 2)
        self.links.tree.setCurrentItem(self.links.tree.topLevelItem(0))
        self.links.remove_button.click()
        self.assertEqual(len(self.links.tasks), 1)
        self.links.link.setPlainText('youtu.be/fixture\nyoutu.be/two')
        self.links.enqueue.click()
        self.assertEqual(len(self.links.tasks), 2)
        self.links.clear_button.click()
        self.assertFalse(self.links.task_by_source)

    def test_link_starts_audio_at_highest_quality_in_m4a(self):
        self.links.link.setPlainText('youtu.be/fixture?si=share')
        with patch('converter.download_audio', return_value={'output': 'audio.m4a', 'warnings': []}) as download:
            self.links.primary.click()
            self.until(lambda: not self.links.busy)
        self.assertEqual(download.call_args.args[0], 'https://www.youtube.com/watch?v=fixture')
        self.assertEqual(download.call_args.args[2], 'M4A')
        self.assertEqual(download.call_args.kwargs['quality'], 'best')
        self.assertEqual(download.call_args.kwargs['media_kind'], 'audio')
        self.assertNotIn('proxy', download.call_args.kwargs)
        self.assertNotIn('cookies', download.call_args.kwargs)


if __name__ == '__main__':
    unittest.main()
