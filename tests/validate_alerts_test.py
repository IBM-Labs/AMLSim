import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import networkx as nx

from validation.validate_alerts import is_cycle, load_alert_param, satisfies_params


def alert_graph(transfers):
    graph = nx.DiGraph()
    graph.graph.update(alert_id="8", alert_type="cycle")
    for source, target, day, amount in transfers:
        graph.add_edge(source, target, date=datetime(2017, 12, day), amount=amount)
    return graph


class CycleValidationTests(unittest.TestCase):
    def test_requires_the_entire_alert_to_be_a_ring(self):
        for edges in [
            [(1303, 626), (626, 130), (130, 397), (397, 180), (180, 485), (485, 945)],
            [(1, 2), (2, 1), (2, 3)],
            [(1, 2), (2, 1), (3, 4), (4, 3)],
            [(1, 1)],
        ]:
            with self.subTest(edges=edges):
                graph = alert_graph((source, target, 12, 100) for source, target in edges)
                self.assertFalse(is_cycle(graph, is_ordered=False))

    def test_ordered_cycle_follows_edges_when_dates_tie(self):
        graph = alert_graph([(3, 1, 13, 81), (2, 3, 12, 90), (1, 2, 12, 100)])
        self.assertTrue(is_cycle(graph))

    def test_cycle_schedule_controls_date_order(self):
        graph = alert_graph([(1, 2, 12, 100), (2, 3, 14, 81), (3, 1, 13, 90)])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "alerts.csv"
            path.write_text(
                "count,type,schedule_id,min_accounts,max_accounts,min_amount,max_amount,"
                "min_period,max_period,bank_id,is_sar\n"
                "1,cycle,0,3,3,90,110,3,3,,True\n"
                "1,cycle,1,3,3,90,110,3,3,,True\n"
                "1,cycle,2,3,3,90,110,3,3,,True\n",
                encoding="ascii",
            )
            params = load_alert_param(path)

        self.assertFalse(satisfies_params(graph, params[2]))
        self.assertFalse(satisfies_params(graph, params[3]))
        self.assertTrue(satisfies_params(graph, params[4]))
