const POLL_INTERVAL_MS = 2000;
// The component can take another five seconds to check saved state at expiry.
const FINAL_CHECK_WINDOW_MS = 10000;

export function pollLogin({ page, deadline, getResult, onResult, clock = globalThis }) {
    let pollTimer;
    let request;
    let stopped = false;
    const resultDeadline = deadline + FINAL_CHECK_WINDOW_MS;
    const deadlineTimer = clock.setTimeout(timeOut, Math.max(0, resultDeadline - clock.Date.now()));

    function pause() {
        clock.clearTimeout(pollTimer);
        request?.abort();
        request = undefined;
    }

    function stop() {
        stopped = true;
        pause();
        clock.clearTimeout(deadlineTimer);
        page.removeEventListener('visibilitychange', visibilityChanged);
    }

    function finish(result) {
        stop();
        onResult(result);
    }

    function timeOut() {
        finish({ state: 'failed', code: 'login_state_unknown', args: {} });
    }

    async function poll() {
        if (stopped || page.hidden) return;
        if (clock.Date.now() >= resultDeadline) {
            timeOut();
            return;
        }
        const controller = new AbortController();
        request = controller;
        let result;
        try {
            result = await getResult(controller.signal);
        } catch (error) {
            if (error.status === 401 || error.status === 404) {
                result = { state: 'failed', code: error.code, args: error.args };
            }
        }
        if (controller !== request) return;
        request = undefined;
        if (clock.Date.now() >= resultDeadline) timeOut();
        else if (result && result.state !== 'waiting') finish(result);
        else pollTimer = clock.setTimeout(poll, POLL_INTERVAL_MS);
    }

    function visibilityChanged() {
        pause();
        if (!page.hidden) poll();
    }

    page.addEventListener('visibilitychange', visibilityChanged);
    if (!page.hidden) pollTimer = clock.setTimeout(poll, 0);
    return stop;
}
