"""
    .. module:: eventsgroup
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Events API group for :class:`VSphereClient`.  The legacy
        ext-module surface did not include events; this group is new.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Callable, List, Optional

from ccai.restclient.vsphere.apigroups.basegroup import (
    BaseGroup,
    raise_unsupported_operation,
)
from ccai.restclient.vsphere.apigroups.eventstream import (
    DEFAULT_EVENT_BUFFER_LIMIT,
    EventStream,
)
from ccai.restclient.vsphere.aspectsvsphere import (
    AspectsVSphere,
    DEFAULT_VSPHERE_ASPECTS,
)
from ccai.restclient.vsphere.specs.eventfilter import EventFilter


class EventsGroup(BaseGroup):
    """
        Events operations.

        Provides ``stream(filter, aspects)`` which returns an
        :class:`EventStream` iterator over vCenter events.
    """

    BASE_LEAF = "/api/cis/tasks/events"

    def stream(
        self,
        *,
        filter: EventFilter,
        aspects: AspectsVSphere = DEFAULT_VSPHERE_ASPECTS,
        buffer_limit: int = DEFAULT_EVENT_BUFFER_LIMIT,
        fetcher: Optional[Callable[[Optional[str], EventFilter], List[dict]]] = None,
        sleeper: Optional[Callable[[float], None]] = None,
    ) -> EventStream:
        """
            Return an iterator that yields :class:`EventRecord` entries
            matching ``filter`` as they arrive from vCenter.

            ``fetcher`` supplies the event batches.  The former default
            fetcher polled ``/api/cis/tasks/events``, which is not part of
            the vSphere Automation REST API (it is read as a task id), so
            omitting ``fetcher`` is deprecated and raises
            :class:`SemanticError` (decision D23, MYT-658).

            :param filter: :class:`EventFilter` to apply.
            :param aspects: Behaviour controls.
            :param buffer_limit: Local backpressure buffer cap.
            :param fetcher: Optional injected callable.
            :param sleeper: Optional override for ``time.sleep``.

            :returns: An :class:`EventStream`.

            :raises: SemanticError when ``fetcher`` is omitted.
        """
        if fetcher is None:
            self._fetch_events(last_seen=None, active_filter=filter, aspects=aspects)

        rtnval = EventStream(
            fetcher=fetcher,
            filter=filter,
            poll_interval=aspects.completion_interval,
            buffer_limit=buffer_limit,
            sleeper=sleeper,
            logger=aspects.logger,
        )
        return rtnval

    def _fetch_events(
        self,
        *,
        last_seen: Optional[str],
        active_filter: EventFilter,
        aspects: AspectsVSphere,
    ) -> List[dict]:
        """
            Deprecated default fetcher: ``GET /api/cis/tasks/events`` is
            not part of the vSphere Automation REST API, so this method
            always raises.

            :param last_seen: The id of the last event observed.
            :param active_filter: The active :class:`EventFilter`.
            :param aspects: Behaviour controls.

            :returns: Never returns.

            :raises: SemanticError
        """
        _ = (last_seen, active_filter, aspects)
        raise_unsupported_operation(
            operation="EventsGroup.stream (default fetcher)",
            endpoint="GET " + self.BASE_LEAF,
            remedy="pass a fetcher(last_seen, filter) that reads events from a "
                   "supported source, e.g. the vSphere Web Services (SOAP) "
                   "EventManager via pyVmomi.",
        )
        return None
