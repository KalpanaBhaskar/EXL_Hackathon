"""UnitedHealthcare commercial fixture and controlled live-pilot crawler."""

from ingestion.crawlers.live_payer_crawler import LiveCommercialPayerCrawler


class UHCCrawler(LiveCommercialPayerCrawler):
    payer_code = "UHC"
