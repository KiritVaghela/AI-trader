from unittest.mock import Mock
import pytest
from broker.live_readiness import snapshot

def client():
    k = Mock(spec=["profile","orders","trades","positions","margins"])
    k.profile.return_value = {"user_id":"TEST"}
    k.orders.return_value = []
    k.trades.return_value = []
    k.positions.return_value = {"net":[]}
    k.margins.return_value = {"equity":{}}
    return k

def test_read_only_snapshot():
    k = client()
    assert snapshot(k,"TEST")["live_execution_enabled"] is False

def test_wrong_account():
    k = client()
    with pytest.raises(RuntimeError):
        snapshot(k,"OTHER")
    k.orders.assert_not_called()

@pytest.mark.parametrize("method", ["orders","trades","positions","margins"])
def test_failed_read(method):
    k = client()
    getattr(k,method).side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        snapshot(k,"TEST")

def test_missing_net_positions():
    k = client()
    k.positions.return_value = {}
    with pytest.raises(RuntimeError):
        snapshot(k,"TEST")
