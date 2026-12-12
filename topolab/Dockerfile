# topolab web UI + CLI. Build: docker build -t topolab topolab/   Run: docker run --rm -p 127.0.0.1:8080:8080 topolab
FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml ./
COPY src ./src
COPY examples ./examples
RUN pip install --no-cache-dir . && useradd -m topolab
USER topolab
EXPOSE 8080
# the UI has no login: publish the port on 127.0.0.1 only (see the run line above)
ENTRYPOINT ["topolab"]
CMD ["serve", "--host", "0.0.0.0", "--port", "8080"]
