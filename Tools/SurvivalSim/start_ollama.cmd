@echo off
rem Starts the local Ollama server with the settings requested for the survival simulation.
set OLLAMA_VULKAN=1
set CUDA_VISIBLE_DEVICES=-1
rem run the model on the Intel Arc iGPU (Vulkan device 0) so the RTX stays free for Unreal
set OLLAMA_IGPU_ENABLE=1
set GGML_VK_VISIBLE_DEVICES=0
set OLLAMA_CONTEXT_LENGTH=4096
set OLLAMA_KEEP_ALIVE=60m
ollama serve
