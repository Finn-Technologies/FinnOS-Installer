import dataclasses
import json
import threading
import time
import unittest

from finnos_installer import content, diskbar, preview
from finnos_installer.flow import Flow
from finnos_installer.model import (
    GIB,
    MINIMUM_FINNOS,
    Cancelled,
    Choice,
    Part,
    PartKind,
    Report,
    SetupError,
    Situation,
    Source,
    State,
    Step,
    limits_for,
)


class Window:
    """Runs what the flow posts on the test's thread, like a main loop does."""

    def __init__(self):
        self.pages, self.uses, self.questions, self.closed = [], [], [], False
        self.queue, self.ready = [], threading.Condition()

    def show(self, page, view, back):
        self.pages.append((page, view))

    def show_use(self, use):
        self.uses.append(use)

    def show_fraction(self, fraction):
        pass

    def show_busy(self, busy):
        pass

    def ask(self, question, accepted):
        self.questions.append((question, accepted))

    def post(self, action):
        with self.ready:
            self.queue.append(action)
            self.ready.notify()

    def close(self):
        self.closed = True

    def until(self, condition):
        end = time.monotonic() + 10
        while not condition():
            with self.ready:
                if not self.queue and not self.ready.wait(end - time.monotonic()):
                    raise AssertionError(f"Timed out on {self.pages[-1]}")
                action = self.queue.pop(0)
            action()


class Backend:
    def __init__(self, report, state=State.NOT_STARTED):
        self.report, self.state, self.calls, self.problem = report, state, [], None

    def situation(self):
        return Situation(self.state, "Fedora")

    def check(self):
        return self.report

    def prepare(self, report, choice, progress, cancel):
        self.calls.append(("prepare", choice))
        progress(Step.DOWNLOAD, 0.5)
        if self.problem:
            raise self.problem
        progress(Step.SPACE, None)
        self.state = State.RESTART

    def _act(self, name, *words):
        self.calls.append((name, *words))
        if self.problem:
            problem, self.problem = self.problem, None
            raise problem

    def restart(self):
        self._act("restart")

    def restart_to_firmware(self):
        self._act("firmware")

    def finish(self, confirmed):
        self._act("finish", confirmed)

    def undo(self, confirmed):
        self._act("undo", confirmed)
        self.state = State.NOT_STARTED


class FlowTest(unittest.TestCase):
    def start(self, page="several", state=State.NOT_STARTED):
        self.window = Window()
        self.backend = Backend(preview.report("Fedora", page), state)
        self.flow = Flow(self.backend, self.window, "Fedora")
        self.flow.check()
        self.window.until(lambda: self.flow.report or self.flow.situation_now)

    def test_unallocated_space_comes_first(self):
        self.start()
        self.assertFalse(self.flow.source.shrinks)
        self.start("space")
        self.assertTrue(self.flow.source.shrinks)

    def test_choice_is_kept_when_going_back(self):
        self.start()
        self.flow.choose_space()
        self.flow.choose_source(0)
        self.flow.choose_size(77)
        self.flow.review()
        self.flow.back()
        self.flow.back()
        before = len(self.window.pages)
        self.window.until(lambda: len(self.window.pages) > before)
        self.assertTrue(self.flow.source.shrinks)
        self.assertEqual(self.flow.gigabytes, 77)

    def test_size_stays_in_its_limits(self):
        self.start()
        self.flow.choose_size(1)
        self.assertEqual(self.flow.gigabytes, 20)
        self.flow.choose_size(9999)
        self.assertEqual(self.flow.choice.size, self.flow.source.limits.maximum)

    def test_prepare_then_undo(self):
        self.start()
        self.flow.review()
        self.flow.prepare()
        self.window.until(lambda: self.flow.page == "status")
        self.assertEqual(self.window.pages[-1][1].title, "Restart to install FinnOS")
        self.flow.secondary()
        self.window.until(lambda: self.flow.page == "check")
        self.assertIn(("undo", False), self.backend.calls)

    def test_failure_and_cancel_while_preparing(self):
        self.start()
        self.backend.problem = SetupError("It broke.")
        self.flow.prepare()
        self.window.until(lambda: self.window.pages[-1][1].problem)
        self.assertEqual(self.window.pages[-1][1].problem.text, "It broke.")
        self.assertTrue(self.flow.may_close())
        self.backend.problem = Cancelled()
        self.flow.prepare()
        self.window.until(lambda: self.flow.page == "review")

    def test_closing_during_the_download_cancels_it_first(self):
        self.start()
        self.backend.problem = Cancelled()
        self.flow.prepare()
        self.assertFalse(self.flow.may_close())
        self.assertTrue(self.flow.cancel_download.is_set())
        self.window.until(lambda: self.window.closed)

    def test_window_stays_open_while_the_disk_changes(self):
        self.start()
        self.flow.page, self.flow.step, self.flow.busy, self.flow._running = "progress", Step.SPACE, True, True
        self.assertFalse(self.flow.may_close())

    def test_a_failed_action_can_be_tried_again(self):
        self.start(state=State.INSTALLED)
        self.backend.problem = SetupError("Busy.")
        self.flow.primary()
        self.window.until(lambda: self.window.pages[-1][1].notice)
        self.assertEqual(self.window.pages[-1][1].notice.title, "That did not work")
        self.flow.primary()
        self.window.until(lambda: self.window.pages[-1][1].title == "All done")
        self.assertEqual(self.backend.calls, [("finish", False)] * 2)

    def test_removing_an_unconfirmed_finnos_asks_first(self):
        self.start(state=State.UNCONFIRMED)
        self.flow.secondary()
        self.assertEqual(self.backend.calls, [])
        question, accepted = self.window.questions[0]
        self.assertTrue(question.destructive)
        accepted()
        self.window.until(lambda: self.backend.calls)
        self.assertEqual(self.backend.calls, [("undo", True)])


class ContentTest(unittest.TestCase):
    def report(self, extra):
        parts = [
            Part("esp", "System partition", GIB // 2, PartKind.SMALL),
            Part("root", "Fedora", 200 * GIB, PartKind.SYSTEM, "system"),
            Part("free", "Unallocated", extra, PartKind.FREE),
        ]
        source = Source("root", True, limits_for(150 * GIB), 140 * GIB, "Btrfs", extra=extra)
        return Report("Fedora", [], "Disk", sum(part.size for part in parts), parts, [source])

    def test_parts_always_add_up(self):
        for page in ("space", "several"):
            report = preview.report("Fedora", page)
            for source in report.usable_sources:
                use = content.space_use(report, Choice(source, 40 * GIB))
                self.assertEqual(sum(part.size for part in use.parts), sum(part.size for part in report.parts))
                self.assertIn("FinnOS 40 GB", use.summary)

    def test_space_behind_the_system_is_used_first(self):
        report = self.report(30 * GIB)
        use = content.space_use(report, Choice(report.sources[0], 50 * GIB))
        self.assertEqual([part.kind.value for part in use.parts], ["system", "finnos", "small"])
        self.assertEqual(use.keeps, "180 GB")
        self.assertEqual(sum(part.size for part in use.parts), report.disk_size)

    def test_finnos_is_at_the_end_of_unallocated_space(self):
        report = preview.report("Fedora", "several")
        use = content.space_use(report, Choice(report.sources[1], 40 * GIB))
        self.assertEqual([part.kind.value for part in use.parts][-3:], ["free", "finnos", "small"])

    def test_report_survives_json(self):
        report = preview.report("Fedora", "several")
        self.assertEqual(Report.from_dict(json.loads(json.dumps(dataclasses.asdict(report)))), report)
        situation = Situation(State.FAILED, "Fedora", "It broke.")
        self.assertEqual(Situation.from_dict(json.loads(json.dumps(dataclasses.asdict(situation)))), situation)

    def test_words_fit_where_the_space_came_from(self):
        for state in (State.INSTALLED, State.FAILED, State.UNCONFIRMED, State.INTERRUPTED):
            text = content.status_view(Situation(state, "Fedora")).detail
            self.assertRegex(text, "back to Fedora")
            self.assertNotIn("back to Fedora", content.status_view(Situation(state, "Fedora", shrunk=False)).detail)

    def test_limits(self):
        self.assertFalse(limits_for(MINIMUM_FINNOS).possible)
        self.assertEqual(limits_for(24 * GIB).maximum, 20 * GIB)
        self.assertEqual(limits_for(500 * GIB).suggested, 64 * GIB)

    def test_disk_bar_widths(self):
        widths = diskbar.widths([900 * GIB, 1, 1], 800)
        self.assertAlmostEqual(sum(widths), 800 - 2 * diskbar.GAP)
        self.assertGreaterEqual(min(widths), diskbar.MINIMUM)


if __name__ == "__main__":
    unittest.main()
