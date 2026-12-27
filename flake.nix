# See uv2nix docs: https://pyproject-nix.github.io/uv2nix/
{
  description = "Dev shell for ptb-a2a-claude, built with uv2nix";
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";
    pyproject-nix = {
      url = "github:pyproject-nix/pyproject.nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    uv2nix = {
      url = "github:pyproject-nix/uv2nix";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.pyproject-nix.follows = "pyproject-nix";
    };
    pyproject-build-systems = {
      url = "github:pyproject-nix/build-system-pkgs";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.pyproject-nix.follows = "pyproject-nix";
      inputs.uv2nix.follows = "uv2nix";
    };
  };

  outputs = {nixpkgs, ...} @ inputs: let
    systems = ["x86_64-linux" "aarch64-darwin"];

    mkPythonEnv = pkgs: let
      python = pkgs.python3;
      workspace = inputs.uv2nix.lib.workspace.loadWorkspace {workspaceRoot = ./.;};
      overlay = workspace.mkPyprojectOverlay {
        sourcePreference = "wheel";
      };
      baseSet = pkgs.callPackage inputs.pyproject-nix.build.packages {inherit python;};
      pythonSet = baseSet.overrideScope (
        pkgs.lib.composeManyExtensions [
          inputs.pyproject-build-systems.overlays.default
          overlay
        ]
      );
      editableOverlay = workspace.mkEditablePyprojectOverlay {
        root = "$REPO_ROOT"; # env var pointing to editable root directory
      };
      editablePythonSet = pythonSet.overrideScope editableOverlay;
    in {
      venv = editablePythonSet.mkVirtualEnv "py-venv" workspace.deps.default;
      python = editablePythonSet.python;
    };
  in {
    devShells = nixpkgs.lib.genAttrs systems (system: {
      default = let
        pkgs = nixpkgs.legacyPackages.${system};
        pythonEnv = mkPythonEnv pkgs;
      in (pkgs.mkShellNoCC {
        packages =
          [pythonEnv.venv]
          ++ (with pkgs; [
            uv
            basedpyright
            ruff
          ]);

        env = {
          UV_NO_SYNC = "1"; # uv to not install .venv (same as --no-sync)
          UV_PYTHON = pythonEnv.python.interpreter; # uv to use Nix's interpreter (must match mkVenv)
          UV_PYTHON_DOWNLOADS = "never"; # uv to not manage Python interpreters
        };

        shellHook = ''
          # Eliminate side effects from Nixpkgs Python builders
          unset PYTHONPATH
          # Tell venv where are the directory editable packages
          export REPO_ROOT=$(git rev-parse --show-toplevel)
        '';
      });
    });
  };
}
