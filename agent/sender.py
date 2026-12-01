"""Envio do inventário para a API."""
import requests


class SendError(Exception):
    """Falha ao enviar o inventário (conexão, autenticação ou validação)."""


def send_inventory(data: dict, api_url: str, token: str, timeout: int = 15) -> dict:
    headers = {"Authorization": f"Bearer {token}"}
    try:
        response = requests.post(api_url, json=data, headers=headers, timeout=timeout)
    except requests.RequestException as exc:
        raise SendError(f"Não foi possível conectar à API em {api_url}: {exc}") from exc

    if response.status_code == 401:
        raise SendError("A API recusou o token. Confira INVENTORY_API_TOKEN no .env.")
    if response.status_code not in (200, 201):
        raise SendError(f"A API respondeu {response.status_code}: {response.text[:500]}")
    return response.json()
