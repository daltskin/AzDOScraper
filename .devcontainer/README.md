# DevContainer for Azure DevOps Scraper

This devcontainer provides a fully configured development environment for the Azure DevOps Scraper project.

## What's Included

### Base Image
- Python 3.11 on Debian Bullseye
- Git and GitHub CLI
- Common development tools

### Python Packages
All dependencies from `requirements.txt` are automatically installed:
- `aiohttp` - Async HTTP client
- `azure-devops` - Azure DevOps Python SDK
- `msrest` - Microsoft REST client
- `requests` - HTTP library

### Development Tools
- `black` - Code formatter
- `flake8` - Linting
- `pylint` - Code analysis
- `pytest` - Testing framework
- `ipython` - Enhanced Python shell

### VS Code Extensions
- Python (ms-python.python)
- Pylance (ms-python.vscode-pylance)
- Black Formatter (ms-python.black-formatter)
- Flake8 (ms-python.flake8)
- Azure DevOps (ms-azuretools.vscode-azuredevops)
- GitHub Copilot (GitHub.copilot)

## Usage

### Opening in DevContainer

1. **Using VS Code:**
   - Open the project folder in VS Code
   - Click on the green icon in the bottom-left corner
   - Select "Reopen in Container"
   - Wait for the container to build and initialize

2. **Using Command Palette:**
   - Press `Ctrl+Shift+P` (or `Cmd+Shift+P` on Mac)
   - Type "Dev Containers: Reopen in Container"
   - Press Enter

### First Time Setup

The container will automatically:
1. Build the Docker image with Python 3.11
2. Install all system dependencies
3. Run `pip install -r requirements.txt`
4. Configure VS Code settings and extensions

### Running the Application

Once inside the container:

```bash
# Edit your keyterms file
nano keyterms.txt

# Run the scraper
python azdo_scraper.py https://dev.azure.com/myorg MyProject your-pat-token

# Or run interactively
python azdo_scraper.py
```

### Azure Credentials

The devcontainer mounts your local `~/.azure` directory, so any Azure credentials you have configured locally will be available in the container.

## Features

### Automatic Code Formatting
- Code is automatically formatted with Black on save
- Imports are automatically organized

### Linting
- Flake8 runs automatically to catch code issues
- Type checking is enabled with Pylance

### Debugging
- Full Python debugging support
- Set breakpoints and inspect variables
- Step through code execution

## Customization

### Adding Dependencies

To add new Python packages:
1. Add them to `requirements.txt`
2. Rebuild the container: `Ctrl+Shift+P` → "Dev Containers: Rebuild Container"

Or install directly in the running container:
```bash
pip install package-name
```

### Modifying VS Code Settings

Edit `.devcontainer/devcontainer.json` in the `customizations.vscode.settings` section.

### Adding VS Code Extensions

Add extension IDs to the `customizations.vscode.extensions` array in `devcontainer.json`.

## Troubleshooting

### Container Won't Build
- Ensure Docker is running
- Check Docker has enough resources (4GB+ RAM recommended)
- Try rebuilding: `Ctrl+Shift+P` → "Dev Containers: Rebuild Container"

### Dependencies Not Installing
- Check `requirements.txt` for syntax errors
- Manually run: `pip install -r requirements.txt`
- Check the container logs for error messages

### Python Not Found
- The Python interpreter is at `/usr/local/bin/python`
- This is set automatically in the container

## Benefits

✅ **Consistent Environment** - Everyone on the team uses the same setup  
✅ **No Local Setup** - No need to install Python or dependencies locally  
✅ **Isolated** - Project dependencies don't interfere with other projects  
✅ **Fast Onboarding** - New team members can start coding immediately  
✅ **Reproducible** - Same environment in development and CI/CD  
