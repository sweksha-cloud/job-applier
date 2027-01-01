# Leaf Disease Classifier (made-up class project for testing)

## Setup
Four-person class project. We fine-tuned a ResNet-18 in PyTorch on 5,400 leaf photos in 6 classes.

## My part
I cleaned the dataset and ran the evaluation. I found 310 near-duplicate photos split across the training and test sets, which had made our accuracy look too good. After removing them, test accuracy went from 96% to 88%, and we reported the lower number.

## Results
The rare "rust" class had the worst recall, 61%. Weighted sampling raised it to 74%.
