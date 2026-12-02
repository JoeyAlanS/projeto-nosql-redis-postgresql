"""Cache-aside com os bancos reais: acerto, falta e invalidação após escrita."""
import random
import unittest

from app.cache_aside import CacheAsideStore
from app.store import Conflict, Missing, PostgresStore, pg_connect, redis_connect

TS = 2_100_000_000  # fora da massa carregada


class CacheAsideContracts(unittest.TestCase):
    def setUp(self):
        self.pg_conn = pg_connect()
        self.pg_conn.autocommit = True
        self.rd = redis_connect()
        self.pg = PostgresStore(self.pg_conn)
        self.cache = CacheAsideStore(self.pg, self.rd)
        self.cache.clear()
        self.rid = 9_100_000_000_000 + random.randrange(1_000_000)
        self.row = dict(id=self.rid, sensor_id=1, ts=TS, temperature_centi=2500, humidity_centi=5000)

    def tearDown(self):
        self.pg_conn.execute('DELETE FROM readings WHERE id=%s', (self.rid,))
        self.pg_conn.close()
        self.rd.close()

    def window(self, sensor):
        return self.cache.history(sensor, TS - 10, TS + 10, 10), self.pg.history(sensor, TS - 10, TS + 10, 10)

    def test_miss_then_hit_returns_same_as_postgres(self):
        ids = self.pg.sensor_ids('Laboratório')
        first = self.cache.summary(ids, 1, 4_102_444_800)
        self.assertEqual(self.cache.last, 'miss')
        second = self.cache.summary(ids, 1, 4_102_444_800)
        self.assertEqual(self.cache.last, 'hit')
        self.assertEqual(first, second)
        self.assertEqual(second, self.pg.summary(ids, 1, 4_102_444_800))
        self.assertEqual(self.cache.stats()['hits'], 1)

    def test_missing_point_is_cached_until_created(self):
        self.assertIsNone(self.cache.point(self.rid))
        self.assertIsNone(self.cache.point(self.rid))
        self.assertEqual(self.cache.last, 'hit')
        self.cache.create(self.row)
        self.assertEqual(self.cache.point(self.rid), self.row)
        self.assertEqual(self.cache.last, 'miss')

    def test_create_update_delete_invalidate_history_and_summary(self):
        self.assertEqual(self.window(1)[0], [])
        before = self.cache.summary([1, 2], TS - 10, TS + 10)
        self.cache.create(self.row)
        cached, real = self.window(1)
        self.assertEqual(cached, real)
        self.assertEqual(cached, [self.row])
        self.assertEqual(self.cache.summary([1, 2], TS - 10, TS + 10)['count'], before['count'] + 1)
        # A leitura muda de sensor: as cópias dos dois sensores precisam ser invalidadas.
        moved = dict(self.row, sensor_id=2, temperature_centi=3300)
        self.assertEqual(self.window(2)[0], [])
        self.assertEqual(self.cache.update(self.rid, {k: moved[k] for k in moved if k != 'id'}), moved)
        self.assertEqual(self.window(1)[0], [])
        self.assertEqual(self.window(2)[0], [moved])
        self.assertEqual(self.cache.point(self.rid), moved)
        summary = self.cache.summary([1, 2], TS - 10, TS + 10)
        self.assertEqual(summary, self.pg.summary([1, 2], TS - 10, TS + 10))
        self.assertEqual(summary['alerts'], 1)
        self.assertEqual(self.cache.delete(self.rid), moved)
        self.assertEqual(self.window(2)[0], [])
        self.assertIsNone(self.cache.point(self.rid))
        self.assertEqual(self.cache.summary([1, 2], TS - 10, TS + 10), before)

    def test_errors_do_not_invalidate_or_write(self):
        self.cache.create(self.row)
        with self.assertRaises(Conflict):
            self.cache.create(self.row)
        with self.assertRaises(Missing):
            self.cache.update(self.rid + 1, {k: self.row[k] for k in self.row if k != 'id'})
        with self.assertRaises(Missing):
            self.cache.delete(self.rid + 1)
        self.assertEqual(self.cache.point(self.rid), self.row)

    def test_clear_invalidates_everything(self):
        self.cache.summary([3], 1, 4_102_444_800)
        self.cache.summary([3], 1, 4_102_444_800)
        self.assertEqual(self.cache.last, 'hit')
        self.cache.clear()
        self.cache.summary([3], 1, 4_102_444_800)
        self.assertEqual(self.cache.last, 'miss')

    def test_cache_keys_are_separate_from_redis_database(self):
        self.cache.point(1)
        keys = list(self.rd.scan_iter('iot:cache:point:1:*', count=1000))
        self.assertTrue(keys)
        self.assertTrue(all(k.startswith('iot:cache:') for k in keys))
        self.assertLessEqual(self.rd.ttl(keys[0]), self.cache.ttl)


if __name__ == '__main__':
    unittest.main()
