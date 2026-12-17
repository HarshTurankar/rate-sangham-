"""Interruptible recovery; retry complete ADF operations using fresh sessions."""
class Paused(Exception):
    pass

def wait(stop, seconds):
    if stop.is_set() or stop.wait(seconds):
        raise Paused()

def retry(operation, stop, report, attempts=3):
    for attempt in range(attempts):
        if stop.is_set():
            raise Paused()
        try:
            return operation()
        except Paused:
            raise
        except Exception as exc:
            response = getattr(exc, 'response', None)
            status = getattr(response, 'status_code', None)
            # Respect denials and throttling: no alternate IPs or bypasses.
            delay = (2, 5, 10)[attempt]
            if status in (403, 429):
                try:
                    delay = max(60, min(3600, int(response.headers.get('Retry-After', '60'))))
                except (ValueError, AttributeError):
                    delay = 60
            report(f'Request failed ({attempt + 1}/{attempts}): {exc}')
            if status in (403, 429) or attempt + 1 < attempts:
                wait(stop, delay)
            if attempt + 1 == attempts:
                raise
