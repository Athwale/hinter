# Hinter

Text processing software with AI integration for text suggestions or synonym advice.    
Uses python imports: htmlmin2, wxpython, beautifulsoup4, requests

### AI tools
Start your own model: ramalama serve --host 127.0.0.1 hf://ggml-org/gemma-3-4b-it-GGUF  
Connect to it in the GUI using settings.  
Supports standard openai API.

#### Assets
Icons used: https://commons.wikimedia.org/wiki/GNOME_Desktop_icons

### Requirements for building
sudo dnf install gcc-c++ gtk3-devel python3-devel

### Features
Large file support +- 1000 pages.  
Autosave.  
Output cross compatible with LibreOffice.  
Side notes.  
Marking lines.  
Automatic tests for names, duplicate words, common typos...  
AI is not writing for you, it can not access the main file.  
Distraction free writing.  
Basic formatting. (This is a draft tool, final edit should be done in LibreOffice)  
