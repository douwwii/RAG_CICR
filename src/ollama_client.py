"""Transport HTTP Ollama pour un appel de génération structuré."""
import json
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from config import OllamaConfig
from segmentation_schemas import Generation, GenerationError

# Une longueur maximale imposée par la grammaire coupe le texte au caractère près : au dernier caractère
# permis, le modèle n'a plus droit qu'à un jeton d'un caractère et en choisit souvent un d'une autre
# écriture (« según知 »). La grammaire reçoit donc une marge ; la limite réelle est appliquée après coup.
GRAMMAR_LENGTH_MARGIN = 1.5


def grammar_schema(schema):
    """Copie du schéma dont les longueurs maximales de texte ont une marge."""
    if isinstance(schema, list):
        return [grammar_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    copy = {key: grammar_schema(value) for key, value in schema.items()}
    if isinstance(copy.get('maxLength'), int):
        copy['maxLength'] = int(copy['maxLength'] * GRAMMAR_LENGTH_MARGIN)
    return copy


def shorten(text, limit):
    """Début du texte d'au plus `limit` caractères, coupé en fin de phrase ou de mot.

    Le résultat reste un préfixe exact : une citation raccourcie se retrouve toujours dans sa source."""
    head = text[:limit]
    sentence = max(head.rfind(mark) for mark in ('. ', '; ', '! ', '? '))
    if sentence + 1 >= limit * 0.6:
        return head[:sentence + 1]
    word = head.rfind(' ')
    return head[:word].rstrip(' ,;:') if word > 0 else head


def fit_lengths(value, node, root):
    """Raccourcit les textes plus longs que le `maxLength` du schéma ; rend (valeur, modifiée)."""
    if not isinstance(node, dict):
        return value, False
    ref = node.get('$ref')
    if isinstance(ref, str) and ref.startswith('#/'):
        target = root
        for part in ref[2:].split('/'):
            target = target.get(part, {}) if isinstance(target, dict) else {}
        return fit_lengths(value, target, root)
    for key in ('anyOf', 'oneOf', 'allOf'):
        for branch in node.get(key) or []:
            value, changed = fit_lengths(value, branch, root)
            if changed:
                return value, True
    if isinstance(value, str):
        limit = node.get('maxLength')
        if isinstance(limit, int) and len(value) > limit:
            return shorten(value, limit), True
        return value, False
    changed = False
    if isinstance(value, dict):
        for key, item in value.items():
            value[key], item_changed = fit_lengths(item, (node.get('properties') or {}).get(key), root)
            changed |= item_changed
    elif isinstance(value, list):
        for index, item in enumerate(value):
            value[index], item_changed = fit_lengths(item, node.get('items'), root)
            changed |= item_changed
    return value, changed


def fitted_content(content, schema):
    """Contenu JSON aux longueurs du schéma ; le texte brut est gardé tel quel s'il n'y a rien à couper."""
    try:
        value = json.loads(content)
    except ValueError:
        return content
    value, changed = fit_lengths(value, schema, schema)
    return json.dumps(value, ensure_ascii=False) if changed else content


class OllamaClient:
    def __init__(self, config: OllamaConfig):
        self.config = config

    def _request(self, path: str, payload: dict | None = None) -> dict:
        request = Request(
            self.config.base_url.rstrip('/') + path,
            data=None if payload is None else json.dumps(payload, ensure_ascii=False).encode('utf-8'),
            headers={'Content-Type': 'application/json'},
        )
        try:
            with urlopen(request, timeout=self.config.timeout_seconds) as response:
                data = json.load(response)
        except HTTPError as exc:
            exc.close()
            raise GenerationError('http', f'Ollama a répondu HTTP {exc.code}.') from exc
        except (TimeoutError, URLError) as exc:
            timed_out = isinstance(exc, TimeoutError) or isinstance(getattr(exc, 'reason', None), TimeoutError)
            if timed_out:
                raise GenerationError('timeout', 'Délai de réponse Ollama dépassé.') from exc
            raise GenerationError('connection', f'Connexion Ollama impossible ({exc.reason}).') from exc
        except (OSError, HTTPException) as exc:
            raise GenerationError('connection', f'Connexion Ollama interrompue ({exc}).') from exc
        except ValueError as exc:
            raise GenerationError('protocol', 'La réponse HTTP Ollama ne contient pas de JSON lisible.') from exc
        if not isinstance(data, dict) or 'error' in data:
            raise GenerationError('protocol', 'Enveloppe Ollama invalide ou réponse en erreur.')
        return data

    def loaded_models(self) -> dict[str, str | None]:
        return self._models('/api/ps')

    def installed_models(self) -> dict[str, str | None]:
        return self._models('/api/tags')

    def _models(self, path: str) -> dict[str, str | None]:
        models = self._request(path).get('models')
        if not isinstance(models, list):
            raise GenerationError('protocol', f'Liste des modèles invalide ({path}).')
        return {item['name']: item.get('digest') for item in models
                if isinstance(item, dict) and isinstance(item.get('name'), str)}

    def generate(self, system_prompt: str, text: str, schema: dict) -> Generation:
        config = self.config
        constrained = config.output_format == 'schema'
        payload = {
            'model': config.model_name,
            'stream': False,
            'format': grammar_schema(schema) if constrained else 'json',
            'options': {'temperature': config.temperature, 'num_predict': config.num_predict},
            'messages': [
                {'role': 'system', 'content': system_prompt},
                {'role': 'user', 'content': text},
            ],
        }
        if config.think is not None:
            payload['think'] = config.think
        data = self._request('/api/chat', payload)
        message = data.get('message')
        content = message.get('content') if isinstance(message, dict) else None
        if not isinstance(content, str):
            raise GenerationError('protocol', 'Champ message.content absent ou invalide.')

        def integer(key: str) -> int | None:
            value = data.get(key)
            return value if type(value) is int and value >= 0 else None

        total = integer('total_duration')
        generation = integer('eval_duration')
        done_reason = data.get('done_reason')
        result = Generation(
            content=content,
            done_reason=done_reason if isinstance(done_reason, str) else None,
            server_seconds=total / 1e9 if total is not None else None,
            generation_seconds=generation / 1e9 if generation is not None else None,
            input_tokens=integer('prompt_eval_count'), output_tokens=integer('eval_count'),
        )
        if data.get('done') is not True or done_reason == 'length':
            raise GenerationError('truncated', 'Génération interrompue avant la fin.', result)
        if constrained:
            result = result.model_copy(update={'content': fitted_content(content, schema)})
        return result
