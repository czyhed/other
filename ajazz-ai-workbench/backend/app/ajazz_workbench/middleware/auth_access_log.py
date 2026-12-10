"""Uvicorn access records normally include query strings, even on rejected callbacks."""

import logging


class WorkbenchAccessFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5:
            peer, method, target, version, status = args
            if isinstance(target, str) and "/api/workbench/" in target:
                record.args = peer, method, target.partition("?")[0], version, status
        return True


_filter = WorkbenchAccessFilter()


def protect_access_logs() -> None:
    logging.getLogger("uvicorn.access").addFilter(_filter)
