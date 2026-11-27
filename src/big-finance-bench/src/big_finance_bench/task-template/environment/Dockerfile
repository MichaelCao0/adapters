FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Install pinned upstream BigFinanceBench harness (Apache-2.0) into an isolated
# virtualenv used by both the verifier grader and CLI tool wrappers.
# Remove the cloned repository (including data/ and grades/) immediately after
# installation so no benchmark questions, answers, or rubrics reside in the image.
ARG BIG_FINANCE_COMMIT=685f1bfcc6a97cea3d396f37c36bc415db3cb064
RUN python3 -m venv /opt/bfb-env \
    && git clone https://github.com/Rogo-Technologies/big-finance-benchmark.git /tmp/big-finance-benchmark \
    && git -C /tmp/big-finance-benchmark checkout ${BIG_FINANCE_COMMIT} \
    && /opt/bfb-env/bin/pip install --no-cache-dir --upgrade pip \
    && /opt/bfb-env/bin/pip install --no-cache-dir /tmp/big-finance-benchmark \
    && rm -rf /tmp/big-finance-benchmark /root/.cache

WORKDIR /app

COPY tools/ /app/tools/
RUN chmod +x /app/tools/*.py && mkdir -p /app/output

CMD ["/bin/bash"]
