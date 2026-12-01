<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <img src="assets/logo-light.svg" alt="text2sql" width="360">
  </picture>
</p>

# text2sql

Autocomplete, English to SQL, and SQL explanations with a model that runs entirely on your own machine. No API keys, no cloud, and your schema and queries never leave your computer.

## Models

Both models are supported.

**Qwen 3B** is Qwen2.5-Coder-3B, fine-tuned for SQL. It's the most accurate of the two and the one we recommend.

**Custom 400M** is a much smaller model, trained from scratch. It's lighter and faster, and handles simple queries on small schemas.

| Task | Base Qwen | Qwen 3B | Custom 400M |
|---|---|---|---|
| English to SQL | 14.9% | 33.7% | 5.2% |
| Autocomplete | 39.0% | 49.9% | 28.7% |
| Explain SQL | 6.2% | 28.9% | 1.8% |

Base Qwen is the same 3B model before fine-tuning. Scores are accuracy on BIRD Mini-Dev, a public text-to-SQL benchmark, where a query counts as correct if it returns the right results. Explain is scored by turning the explanation back into SQL.

| Model | Download | GPU memory |
|---|---|---|
| [Qwen 3B Q8](https://huggingface.co/JackyJoh/Qwen2.5-Coder-3B-SQL) (recommended) | 3.1 GB | 3.7 GB |
| [Custom 400M](https://huggingface.co/JackyJoh/Cecil-400M-SQL) | 0.8 GB | 1.5 GB |

**Download:** both models are on Hugging Face, at [JackyJoh/Qwen2.5-Coder-3B-SQL](https://huggingface.co/JackyJoh/Qwen2.5-Coder-3B-SQL) and [JackyJoh/Cecil-400M-SQL](https://huggingface.co/JackyJoh/Cecil-400M-SQL). They're GGUF files that run in llama.cpp. The Qwen repo also has a full-precision BF16 file if you want to make your own quants.

## Usage

Coming soon.

## What you'll be able to do

- **Autocomplete:** finish your SQL as you type, in .sql files or in queries inside your code.
- **English to SQL:** write what you need in plain English and get the SQL for it.
- **Explain SQL:** highlight a query, see what it does in plain English.
