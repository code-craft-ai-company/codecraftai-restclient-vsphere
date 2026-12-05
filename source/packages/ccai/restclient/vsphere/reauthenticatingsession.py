"""
    .. module:: reauthenticatingsession
    :platform: Darwin, Linux, Unix, Windows
    :synopsis: Provides :class:`ReauthenticatingSession`, the request
        front through which the API groups and the task handle send
        their calls, re-minting an expired vSphere session once.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2026, Code Craft AI LLC"
__credits__ = []


from typing import Any, TYPE_CHECKING

from requests import Response

from ccai.restclient.vsphere.aspectsvsphere import AspectsVSphere


if TYPE_CHECKING:
    from ccai.restclient.vsphere.vsphereclient import VSphereClient


class ReauthenticatingSession:
    """
        Request front for the session of a :class:`VSphereClient`, used by
        the API groups and :class:`VSphereTaskHandle` for every call.

        Each verb sends the request on the client's current session.  When
        vCenter answers with one of the client's
        ``AUTHENTICATION_FAILURE_STATUSES`` (401: the session expired or was
        revoked, so the request was not executed) and ``aspects.reauthenticate``
        allows it, the session is discarded, a new one is minted and the
        request is sent once more.  A second failure is returned to the caller,
        whose status check raises it.  The status of the final response is not
        checked here.
    """

    def __init__(self, *, client: "VSphereClient", aspects: AspectsVSphere) -> None:
        """
            :param client: The owning :class:`VSphereClient`.
            :param aspects: Behaviour controls of the call; ``reauthenticate``
                decides whether an authentication failure is answered by
                minting a new session.

            :returns: ``None``
        """
        self._client = client
        self._aspects = aspects
        return

    def request(self, method: str, url: str, **request_kwargs: Any) -> Response:
        """
            Send one request, re-authenticating once when the session was
            rejected.

            :param method: HTTP method name (``GET``, ``POST``, ...).
            :param url: Fully-qualified request URL.
            :param request_kwargs: Keyword arguments passed to the session
                verb (``params``, ``json``, ``timeout``, ...).

            :returns: The final :class:`requests.Response`.
        """
        client = self._client
        aspects = self._aspects
        sender_name = method.lower()

        auth_retry = False
        while True:
            session = client.ensure_session(aspects=aspects)
            sender = getattr(session, sender_name)
            resp: Response = sender(url, **request_kwargs)

            status_code = resp.status_code
            if (
                not auth_retry
                and aspects.reauthenticate
                and status_code in client.AUTHENTICATION_FAILURE_STATUSES
            ):
                auth_retry = True
                client.discard_session()
                continue

            break

        rtnval = resp
        return rtnval

    def get(self, url: str, **request_kwargs: Any) -> Response:
        """
            Send a GET.  See :meth:`request`.
        """
        rtnval = self.request("GET", url, **request_kwargs)
        return rtnval

    def post(self, url: str, **request_kwargs: Any) -> Response:
        """
            Send a POST.  See :meth:`request`.
        """
        rtnval = self.request("POST", url, **request_kwargs)
        return rtnval

    def put(self, url: str, **request_kwargs: Any) -> Response:
        """
            Send a PUT.  See :meth:`request`.
        """
        rtnval = self.request("PUT", url, **request_kwargs)
        return rtnval

    def patch(self, url: str, **request_kwargs: Any) -> Response:
        """
            Send a PATCH.  See :meth:`request`.
        """
        rtnval = self.request("PATCH", url, **request_kwargs)
        return rtnval

    def delete(self, url: str, **request_kwargs: Any) -> Response:
        """
            Send a DELETE.  See :meth:`request`.
        """
        rtnval = self.request("DELETE", url, **request_kwargs)
        return rtnval
