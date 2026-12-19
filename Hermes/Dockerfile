FROM nousresearch/hermes-agent:latest

USER root

# 1. Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential curl git procps file ca-certificates gnupg \
    && rm -rf /var/lib/apt/lists/*

# 2. Install GH cli (as root)
RUN (type -p wget >/dev/null || (apt update && apt install wget -y)) \
	&& mkdir -p -m 755 /etc/apt/keyrings \
	&& out=$(mktemp) && wget -nv -O$out https://cli.github.com/packages/githubcli-archive-keyring.gpg \
	&& cat $out | tee /etc/apt/keyrings/githubcli-archive-keyring.gpg > /dev/null \
	&& chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg \
	&& mkdir -p -m 755 /etc/apt/sources.list.d \
	&& echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" | tee /etc/apt/sources.list.d/github-cli.list > /dev/null \
	&& apt update \
	&& apt install gh -y

# 3. Install gcloud cli (as root)
RUN curl https://packages.cloud.google.com/apt/doc/apt-key.gpg | gpg --dearmor -o /usr/share/keyrings/cloud.google.gpg \
	&& echo "deb [signed-by=/usr/share/keyrings/cloud.google.gpg] https://packages.cloud.google.com/apt cloud-sdk main" | tee -a /etc/apt/sources.list.d/google-cloud-sdk.list \
	&& apt-get update \
	&& apt-get install google-cloud-cli -y

# 4. Install jq (as root)
RUN apt install jq -y

# 5. Create a build user so Homebrew allows installation
RUN useradd -m -s /bin/bash brewuser && \
	mkdir -p /home/linuxbrew/.linuxbrew && \
	chown -R brewuser:brewuser /home/linuxbrew

USER brewuser

# 6. Install Homebrew
RUN /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
ENV PATH="/home/linuxbrew/.linuxbrew/bin:${PATH}"

# 7. Install Brew taps/tools
RUN brew install spotify_player
RUN brew tap openhue/cli && brew trust openhue/cli
RUN brew install openhue-cli

USER root
WORKDIR /opt/data
