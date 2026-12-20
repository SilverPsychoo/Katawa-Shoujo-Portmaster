"""One batch per application launch; cached videos never open a cutscene dialog."""
import importlib
from pathlib import Path
import sys
import threading


class PreparationJob:
    def __init__(self, manager, screen):
        self.done = threading.Event()
        self.planned = threading.Event()
        self.cancelled = threading.Event()
        self.message = "Checking video files..."
        self.current = ""
        self.completed = 0
        self.total = 0
        self.fraction = 0.0
        self.needs_work = False
        self.errors = []
        self.error = None
        self.results = {}
        self.thread = threading.Thread(target=self.run, args=(manager, screen), daemon=True)

    @property
    def percent(self):
        if not self.total:
            return 100 if self.done.is_set() and not self.error else 0
        return min(100, int(100 * (self.completed + self.fraction) / self.total))

    def report(self, message):
        self.message = message

    def progress(self, fraction):
        self.fraction = max(self.fraction, min(0.99, max(0.0, fraction)))

    def run(self, manager, screen):
        try:
            manager.prepare_all(screen, self)
        except Exception as exc:
            self.error = str(exc)
        finally:
            self.planned.set()
            self.done.set()


class AutoPreparer:
    def __init__(self, game, port, env):
        self.game = Path(game).resolve()
        self.port = Path(port)
        self.env = dict(env)
        self.job = None

    def begin_all(self, screen):
        if self.job is None:
            self.job = PreparationJob(self, screen)
            self.job.thread.start()
        return self.job

    def prepare_all(self, screen, job):
        tools = str(self.port / "tools")
        if tools not in sys.path:
            sys.path.append(tools)
        core = importlib.import_module("mpv_prepare_core")
        sources, warnings = core.discover_sources(self.game)
        job.errors.extend(warnings)
        profile = core.profile_for_screen(*screen)
        pending = []
        job.total = len(sources)
        for source in sources:
            ready = core.prepared_movie(self.game, source, profile)
            if ready:
                job.results[source.name] = str(ready)
                job.completed += 1
            else:
                pending.append(source)
        job.needs_work = bool(pending)
        job.planned.set()
        if not pending or job.cancelled.is_set():
            return
        encoder = core.find_encoder(env=self.env)
        for source in pending:
            if job.cancelled.is_set():
                break
            job.current = source.name.rsplit("/", 1)[-1]
            job.fraction = 0.0
            try:
                result = core.prepare_one(self.game, source, encoder, profile, env=self.env,
                                         cancelled=job.cancelled.is_set,
                                         report=job.report, progress_callback=job.progress)
                job.results[source.name] = str(result)
                job.completed += 1
            except core.PreparationCancelled:
                break
            except Exception as exc:
                job.errors.append("%s: %s" % (source.name, exc))
            job.fraction = 0.0
        if job.errors:
            job.error = "Some videos could not be prepared. See mpv-video.log."
        job.message = "Videos ready." if not job.error else job.error
