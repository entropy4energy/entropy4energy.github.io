// Status is set at build time (see build.py); this only flips a posting that
// was open when the site was built to Closed once its closing date has passed.
// textContent, not innerText: innerText is empty inside a collapsed <details>.
// A posting stays open through its closing date, as in build.py. A Jobs-note
// sentence tied to a posting (data-job) goes when that posting closes, and the
// closed-hiring sentence returns once no such sentence is left.
(() => {
  const today = new Date();
  for (const jobClosed of document.querySelectorAll('.job-date-close')) {
    const closeDate = new Date(jobClosed.querySelector('.job-date-close-text').textContent);
    closeDate.setDate(closeDate.getDate() + 1);
    if (closeDate <= today) {
      const jobStatus = jobClosed.parentNode.querySelector('.job-date-stat-text');
      jobStatus.classList.remove('open');
      jobStatus.classList.add('closed');
      jobStatus.textContent = 'Closed';
      const id = jobClosed.closest('.job').dataset.job;
      if (id) {
        for (const note of document.querySelectorAll(`.job-join-note[data-job="${id}"]`)) {
          note.remove();
        }
      }
    }
  }
  // With no posting's note left, the note says postdoctoral hiring is closed.
  const closedNote = document.querySelector('.job-join-closed');
  if (closedNote && !document.querySelector('.job-join-note')) {
    closedNote.hidden = false;
  }
})();
