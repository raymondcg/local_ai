# Local AI Runner #
* Author: Raymond Gillett
* Level: Basic
* Technologies: 
* Summary: This project is used to 
* Target Product / Container: Currently running as docker containers.

## TODO
* [ ] Secure NGROK
* [ ] Make sure that Ollama uses the right GPU - Seems to be using the CPU right now

## Run via Podman

* Enable nvidia container toolkit in Podman Machinee
```bash
podman machine ssh
# curl -s -L https://nvidia.github.io/libnvidia-container/stable/rpm/nvidia-container-toolkit.repo | \
   sudo tee /etc/yum.repos.d/nvidia-container-toolkit.repo
# sudo yum install -y nvidia-container-toolkit
# sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml
# nvidia-ctk cdi list
```

* If successful, ```nvidia-ctk cdi list``` will show all the devices.

* Create/Update .env configuration file in root of this project use .env.example as the starting point.

```
Ollama_Folder=
Openwebui_Port=3000
NGROK_AUTHTOKEN=
```

* Run Compose
```bash
podman compose up -d
```

* Shut down Containers
```bash
podman compose down # --volumes
```

### Common Error

* Occasionally you get errors and have to regenerate the CDI in ```podman machine ssh```
```bash
nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml && \
nvidia-ctk cdi list
```

### Get Models

* Identify Models you want to get from (Hugging Face)[https://huggingface.co]
	* facebook/opt-125m
	* Qwen/Qwen3-0.6B
	* Qwen/Qwen3.6-27B
	* Qwen/Qwen3-Coder-Next-FP8
	* Qwen/Qwen3-Coder-30B-A3B-Instruct
	* mistralai/Mistral-7B-v0.1
	* meta-llama/Llama-4-Scout-17B-16E
	* meta-llama/Llama-3.2-1B-Instruct
* Download Models Via OpenWebUI ```Admin Panel > Settings > Models > Manage```
* Download models via command line ```ollama pull llama3.2:latest```

## Cursor configuration

* Setup Ngrok endpoint first pointing at the local machine.
* Setup Cursor (Settings > Models)
	* Add the model you have configured in Ollama qwen3.8:27b
	* Disable all other Models
	* Expand API Keys - OpenAI API Key
		* Set API Key to ```Ollama```
		* toggle Use Open AI API Key
		* Override Base URL
		* Use end point from ngrok and add ```/v1``` to the end aka https://example.com/v1
	* Untoggle all other Models

## OpenWeb UI

* Access OpenWebUI
```bash
localhost:3000
```

## Ollama configuration

* Max context size (Ollama defaults to 2k tokens)
```bash
/set parameter num_ctx 32768
/save qwen2.5max
```

* Start with Q4 model with flash attention, and test use case. If smooth go to Q2 or Q3, if problems go to Q8 or more.