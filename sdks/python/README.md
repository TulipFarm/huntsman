# `huntsman-sdk`

Python HTTP client SDK for [Huntsman](https://github.com/TulipFarm/huntsman) (sync `HuntsmanClient` and async `AsyncHuntsmanClient`).

## Install

```sh
pip install huntsman-sdk
```

## Usage

```python
from huntsman_sdk import HuntsmanClient

client = HuntsmanClient("http://127.0.0.1:8080", token="...")
result = client.scrape("https://example.com", only_main_content=True)
if result.status == "completed" and result.data:
    print(result.data.markdown)
```
