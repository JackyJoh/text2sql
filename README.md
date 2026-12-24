<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-dark.svg">
    <img src="assets/logo-light.svg" alt="text2sql" width="360">
  </picture>
</p>

# text2sql

Autocomplete, English to SQL, and SQL explanations with a model that runs entirely on your own machine. No API keys, no cloud, and your schema and queries never leave your computer.

![Asking a question in the text2sql panel, then explaining a query](assets/demo-ask-explain.gif)

![Accepting an autocomplete suggestion with Tab](assets/demo-autocomplete.gif)

## Models

Both models are supported.

**Qwen 3B** is Qwen2.5-Coder-3B, fine-tuned for SQL. It's the most accurate of the two and the one we recommend.

**Cecil 400M** is a much smaller model, trained from scratch. It's lighter and faster, and handles simple queries on small schemas.

| Task | Base Qwen | Qwen 3B | Cecil 400M |
|---|---|---|---|
| English to SQL | 14.9% | 33.7% | 5.2% |
| Autocomplete | 39.0% | 49.9% | 28.7% |
| Explain SQL | 6.2% | 28.9% | 1.8% |

Base Qwen is the same 3B model before fine-tuning. Scores are accuracy on BIRD Mini-Dev, a public text-to-SQL benchmark, where a query counts as correct if it returns the right results. Explain is scored by turning the explanation back into SQL.

| Model | Download | GPU memory |
|---|---|---|
| [Qwen 3B Q8](https://huggingface.co/JackyJoh/Qwen2.5-Coder-3B-SQL) (recommended) | 3.3 GB | 3.7 GB |
| [Cecil 400M](https://huggingface.co/JackyJoh/Cecil-400M-SQL) | 0.8 GB | 1.5 GB |

**Download:** both models are on Hugging Face; GGUF; runs in llama.cpp. Qwen variant is also provided in a full-precision BF16 file.

## How it works

Explore, autocomplete, and Explain work today, in a VS Code extension.

**Explore** is a page in the sidebar where you ask your database a question, like "top 5 customers by revenue", and get the query and its rows. It works with SQLite and Postgres, and it can only read.

Pause while typing a query, and **autocomplete** shows the next part in gray. Press Tab to accept it. You get one clause at a time, or the whole query if a `--` comment above it says what you want:

```sql
-- number of customers per country
SELECT
```

Suggestions that use a table or column your schema doesn't have are hidden.

An **Explain** link appears above every SQL query in your Python, TypeScript, and .sql files. Click it, and a box appears with one sentence describing what the query does, with links to insert it as a comment above the query or copy it. You can also highlight any query, right-click, and choose **text2sql: Explain**.

Behind the scenes, the extension starts a small helper program on your machine. It finds the SQL in your files, turns a query and your schema into a prompt, and asks the model, which runs locally through llama.cpp. The extension can start the model for you, and you can switch models from a list or add your own. Your schema and queries are never sent anywhere.

Setup is one button that installs everything, including the model. The steps are in the [extension's guide](vscode/text2sql/README.md). It runs on Windows for now.

## What you'll be able to do

- **Explain SQL:** highlight a query, see what it does in plain English. Works today.
- **Autocomplete:** finish your SQL as you type, in .sql files or in queries inside your code. Works today.
- **English to SQL:** write what you need in plain English and get the SQL for it. Works today in Explore; calling it from your code is next.

## License

text2sql is under the MIT license. The models have their own:

- **Cecil 400M:** Apache 2.0. You can use it for anything, including at work.
- **Qwen 3B:** the [Qwen Research License](https://huggingface.co/Qwen/Qwen2.5-Coder-3B/blob/main/LICENSE), for non-commercial use only. Built with Qwen.
