import kagglehub

# Download latest version
path = kagglehub.dataset_download("saisirishan/indian-vehicle-dataset")

print("Path to dataset files:", path)