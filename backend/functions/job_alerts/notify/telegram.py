"""Send job alerts and health messages through the Telegram Bot API."""
import requests

from ..digest import sponsorship_line
from ..h1b import H1bLookup
from ..models import Company, Job, JobScore
from .base import NotifyError

API_URL = "https://api.telegram.org/bot{token}/sendMessage"
TIMEOUT_SECONDS = 20


def format_alert(company: Company, job: Job, score: JobScore | None, h1b: str = "") -> str:
    heading = f"{job.title} · {score.score}%" if score else f"{job.title} · not scored"
    place = f"{company.name} · {'; '.join(job.locations)}"
    sponsorship = sponsorship_line(score.sponsorship, score.sponsorship_quote) if score else ""
    lines = (heading, place, h1b, score.reason if score else "", sponsorship, job.url)
    return "\n".join(line for line in lines if line)


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str, sponsors: H1bLookup | None = None) -> None:
        if not token or not chat_id:
            raise ValueError("Telegram token and chat ID are required")
        self._token = token
        self._chat_id = chat_id
        self._sponsors = sponsors or H1bLookup()

    def __call__(self, company: Company, job: Job, score: JobScore | None) -> None:
        h1b = self._sponsors.describe(job.employer or company.name)
        self.send_text(format_alert(company, job, score, h1b))

    def send_text(self, text: str) -> None:
        body = {"chat_id": self._chat_id, "text": text}
        try:
            response = requests.post(API_URL.format(token=self._token), json=body, timeout=TIMEOUT_SECONDS)
        except requests.RequestException as error:
            # Request errors can quote the URL, which contains the token. Keep only the type.
            raise NotifyError(f"Telegram request failed: {type(error).__name__}") from None
        if response.status_code != 200:
            raise NotifyError(f"Telegram returned HTTP {response.status_code}")
