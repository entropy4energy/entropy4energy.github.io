// Status is set at build time (see process_jobs in build.py), which also writes
// the moment each posting closes into data-close: midnight Eastern Time after
// its closing day, as an ISO timestamp with its offset. This closes a posting
// that was open when the site was built once that moment has passed, at page
// load or, on a page left open, when a timer reaches it. The comparison is
// between two instants, so the visitor's time zone does not change it.
// Closing shows the closed notice, unlinks the application links (data-apply)
// and keeps other links. A Jobs-note sentence tied to a posting (data-job)
// goes when that posting closes, and the closed-hiring sentence returns once no
// such sentence is left. Attributes are read with getAttribute, whose argument
// the Closure compiler does not rename.
(() => {
  // setTimeout fires at once for a delay above 2^31 - 1 ms (about 24.8 days),
  // so a later close is reached in steps.
  const MAX_DELAY = 2147483647;
  let timer = null;

  const closeJob = (job) => {
    const status = job.querySelector('.job-date-stat-text');
    status.classList.remove('open');
    status.classList.add('closed');
    status.textContent = 'Closed';
    const notice = job.querySelector('.job-closed-note');
    if (notice) {
      notice.hidden = false;
    }
    for (const link of job.querySelectorAll('a[data-apply]')) {
      while (link.firstChild) {
        link.parentNode.insertBefore(link.firstChild, link);
      }
      link.remove();
    }
    const id = job.getAttribute('data-job');
    if (id) {
      for (const note of document.querySelectorAll(`.job-join-note[data-job="${id}"]`)) {
        note.remove();
      }
    }
  };

  const update = () => {
    const now = Date.now();
    let next = Infinity;
    for (const job of document.querySelectorAll('.job[data-close]')) {
      if (job.querySelector('.job-date-stat-text').textContent === 'Closed') {
        continue;
      }
      const close = Date.parse(job.getAttribute('data-close'));
      if (close <= now) {
        closeJob(job);
      } else {
        next = Math.min(next, close);
      }
    }
    // With no posting's note left, the note says postdoctoral hiring is closed.
    const closedNote = document.querySelector('.job-join-closed');
    if (closedNote && !document.querySelector('.job-join-note')) {
      closedNote.hidden = false;
    }
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
    if (next !== Infinity) {
      timer = setTimeout(update, Math.min(next - now, MAX_DELAY));
    }
  };

  update();
  // Browsers slow timers in background tabs and stop them during sleep, so
  // check again whenever the page comes back into view.
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') {
      update();
    }
  });
})();
