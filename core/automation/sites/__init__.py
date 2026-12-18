"""Site-specific behavior, kept out of the shared engine: each hiring site's policy (base.SitePolicy), Workday's request mode
(workday_api) and the job links that need more than opening (links)."""
from core.automation.sites.avature import Avature
from core.automation.sites.careersgov import CareersGov
from core.automation.sites.greenhouse import Greenhouse, on_greenhouse
from core.automation.sites.base import SECURITY_CHECK_KEY, SIGN_IN_STEP, SitePolicy
from core.automation.sites.shopee import Shopee
from core.automation.sites.successfactors import SuccessFactors, on_successfactors
from core.automation.sites.workday import Workday, on_workday
from core.automation.sites.yello import Yello, on_yello

__all__ = ['SECURITY_CHECK_KEY', 'SIGN_IN_STEP', 'SitePolicy', 'DEFAULT', 'WORKDAY', 'policy_for', 'policy_at']
DEFAULT, WORKDAY, GREENHOUSE, YELLO, SUCCESSFACTORS = SitePolicy(), Workday(), Greenhouse(), Yello(), SuccessFactors()
BY_ADAPTER = {'workday': WORKDAY, 'greenhouse': GREENHOUSE, 'shopee': Shopee(), 'avature': Avature(), 'careersgov': CareersGov(), 'yello': YELLO,
              'sap-successfactors': SUCCESSFACTORS}


def policy_for(adapter):
    """The policy for a page the named adapter fills."""
    return BY_ADAPTER.get(adapter, DEFAULT)


def policy_at(url):
    """The policy for a page at this address, before (or without) an adapter: its bot check, its quiet requests."""
    return (WORKDAY if on_workday(url) else GREENHOUSE if on_greenhouse(url) else YELLO if on_yello(url)
            else SUCCESSFACTORS if on_successfactors(url) else DEFAULT)
