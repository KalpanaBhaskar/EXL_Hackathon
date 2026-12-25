"""Aetna Clinical Policy Bulletin (CPB) crawler."""

from ingestion.crawlers.payer_fixture_crawler import CommercialPayerCrawler


class AetnaCrawler(CommercialPayerCrawler):
    payer_code = "AETNA"
