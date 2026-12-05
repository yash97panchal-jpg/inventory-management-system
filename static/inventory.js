"use strict";

const productDialog = document.querySelector("#product-dialog");
const productForm = document.querySelector("#product-form");
const stockDialog = document.querySelector("#stock-dialog");
const stockForm = document.querySelector("#stock-form");

document.querySelector("[data-add]").addEventListener("click", () => {
  productForm.reset();
  productForm.action = productForm.dataset.create;
  document.querySelector("#product-title").textContent = "Add product";
  productDialog.showModal();
});

for (const button of document.querySelectorAll("[data-edit]")) {
  button.addEventListener("click", () => {
    productForm.action = button.dataset.edit;
    for (const field of ["name", "sku", "category", "price", "reorder"]) {
      productForm.elements.namedItem(field).value = button.dataset[field];
    }
    document.querySelector("#product-title").textContent = "Edit product";
    productDialog.showModal();
  });
}

for (const button of document.querySelectorAll("[data-move]")) {
  button.addEventListener("click", () => {
    stockForm.reset();
    stockForm.action = button.dataset.move;
    document.querySelector("#stock-name").textContent = button.dataset.name;
    stockDialog.showModal();
  });
}

for (const button of document.querySelectorAll("[data-close]")) {
  button.addEventListener("click", () => button.closest("dialog").close());
}

for (const form of document.querySelectorAll("[data-archive]")) {
  form.addEventListener("submit", event => {
    if (!window.confirm(`Archive ${form.dataset.archive}? Its stock history will be retained.`)) {
      event.preventDefault();
    }
  });
}
