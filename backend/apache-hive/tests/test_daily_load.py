import unittest
from unittest.mock import patch
from datetime import datetime, timezone
import pandas as pd
from daily_load import snapshot_epoch, completed_price, fetch_price

class DailyLoadTests(unittest.TestCase):
    @patch('daily_load.yf.Ticker')
    def test_yahoo_symbol_preserves_watchlist_ticker_and_exchange_suffix(self, vendor):
        epoch = int(datetime(2026, 12, 4, 22, tzinfo=timezone.utc).timestamp())
        vendor.return_value.history.return_value = pd.DataFrame(
            {'Close': [123.]}, index=pd.to_datetime(['2026-12-04']))
        vendor.return_value.get_history_metadata.return_value = {
            'exchangeName': 'NYQ', 'currency': 'USD'}
        for ticker, symbol in [('BRK.B', 'BRK-B'), ('BRK.A', 'BRK-A'), ('RY.TO', 'RY.TO')]:
            with self.subTest(ticker=ticker):
                row = fetch_price(ticker, epoch)
                vendor.assert_called_with(symbol)
                self.assertEqual(row['ticker'], ticker)

    def test_fixed_est_schedule_in_summer_and_winter(self):
        for month in (1,7):
            now=datetime(2026,month,10,22,0,tzinfo=timezone.utc)
            self.assertEqual(snapshot_epoch(now),int(now.timestamp()))
            before=now.replace(hour=21,minute=59)
            self.assertEqual(snapshot_epoch(before),int(now.timestamp())-86400)

    def test_weekend_uses_friday_and_rejects_unfinished_bar(self):
        history=pd.DataFrame({'Close':[123.,999.]},index=pd.to_datetime(['2026-12-04','2026-12-07']))
        epoch=int(datetime(2026,12,6,22,tzinfo=timezone.utc).timestamp())
        row=completed_price(history,{'exchangeName':'NMS','currency':'USD'},'AAPL',epoch,epoch)
        self.assertEqual(row['close'],123.)
        self.assertEqual(row['market_close_epoch'],int(datetime(2026,12,4,21,tzinfo=timezone.utc).timestamp()))

    def test_missing_expected_session_fails_instead_of_silent_stale_close(self):
        history=pd.DataFrame({'Close':[123.]},index=pd.to_datetime(['2026-12-03']))
        epoch=int(datetime(2026,12,4,22,tzinfo=timezone.utc).timestamp())
        with self.assertRaisesRegex(ValueError,'missing close'):
            completed_price(history,{'exchangeName':'NMS','currency':'USD'},'AAPL',epoch,epoch)

    def test_early_close_holiday(self):
        history=pd.DataFrame({'Close':[123.]},index=pd.to_datetime(['2026-11-27']))
        epoch=int(datetime(2026,11,27,22,tzinfo=timezone.utc).timestamp())
        row=completed_price(history,{'exchangeName':'NYQ','currency':'USD'},'AAPL',epoch,epoch)
        self.assertEqual(row['market_close_epoch'],int(datetime(2026,11,27,18,tzinfo=timezone.utc).timestamp()))

if __name__=='__main__': unittest.main()
